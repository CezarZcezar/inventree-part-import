"""Data importer integration.

InvenTree's data importer (Admin Center > Data Import) works with a registry of
DRF serializers which implement DataImportSerializerMixin. Each serializer is
identified by ``serializer.Meta.model.__name__.lower()``.

This module provides:

- ``PartFullImport``: a lightweight stand-in "model" which gives the importer a
  unique model type (``partfullimport``), a readable name and maps permission
  checks to the Part table.
- ``PartFullImportSerializer``: validates a single row and creates the Part,
  Manufacturer Part, Supplier Part and Parameters inside one transaction.
"""

from __future__ import annotations

from django.core.exceptions import FieldDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils.translation import gettext_lazy as _

import structlog
from rest_framework import serializers

from common.settings import get_global_setting
from company.models import Company, ManufacturerPart, SupplierPart
from importer.mixins import DataImportSerializerMixin
from part.models import Part, PartCategory

logger = structlog.get_logger('inventree')

PLUGIN_SLUG = 'part-import'
PARAMETER_PREFIX = 'parameter_'

TRUE_VALUES = {'1', 'y', 'yes', 't', 'true', 'ok', 'on', 'tak', 'prawda'}
FALSE_VALUES = {'0', 'n', 'no', 'f', 'false', 'off', 'nie', 'fałsz', 'falsz'}


# --------------------------------------------------------------------- model


class _PartFullImportOptions:
    """Minimal subset of Django's model ``_meta`` used by the data importer."""

    # Permission checks (users.permissions.check_user_permission) are performed
    # against the 'part_part' table, i.e. the "Part" role of the user
    app_label = 'part'
    model_name = 'part'
    object_name = 'PartFullImport'

    verbose_name = _('Part + Manufacturer Part + Supplier Part + Parameters')
    verbose_name_plural = verbose_name

    # Fields which the importer may resolve as foreign keys (lookup by pk / name)
    RELATED_FIELDS = {'category': (Part, 'category')}

    def get_field(self, name):
        """Return the model field for related field lookups performed by the importer."""
        if name in self.RELATED_FIELDS:
            model, field = self.RELATED_FIELDS[name]
            return model._meta.get_field(field)

        raise FieldDoesNotExist(f'PartFullImport has no field named {name!r}')


class PartFullImport:
    """Stand-in model class for the combined part import.

    This is deliberately *not* a Django model - no database table or migration
    is needed. The importer only uses the class name (model type), ``_meta`` and,
    for the unsupported "update existing records" mode, ``objects``.
    """

    _meta = _PartFullImportOptions()

    # Only used if "Update existing records" is selected - which this importer rejects
    objects = Part.objects
    DoesNotExist = Part.DoesNotExist


# ------------------------------------------------------------------- helpers


def get_plugin():
    """Return the active plugin instance (or None)."""
    from plugin import registry

    return registry.get_plugin(PLUGIN_SLUG, active=True)


def plugin_setting(key: str, default=None):
    """Read a plugin setting, falling back to the default if the plugin is unavailable."""
    plugin = get_plugin()

    if plugin is None:
        return default

    try:
        return plugin.get_setting(key)
    except Exception:
        return default


def clean_text(value) -> str:
    """Normalise a cell value to a stripped string ('' for empty)."""
    if value is None:
        return ''

    if isinstance(value, bool):
        return 'True' if value else 'False'

    if isinstance(value, float) and value.is_integer():
        value = int(value)

    return str(value).strip()


def parse_bool(value):
    """Parse a boolean-ish value. Returns True / False, or None if not recognised."""
    if isinstance(value, bool):
        return value

    text = clean_text(value).lower()

    if text in TRUE_VALUES:
        return True

    if text in FALSE_VALUES:
        return False

    return None


def part_parameter_templates():
    """Return the enabled part parameter templates offered for import.

    Limited to the names listed in the PARAMETERS plugin setting (in that order).
    If the setting is empty, all templates are returned.
    """
    from django.contrib.contenttypes.models import ContentType
    from django.db.models import Q

    from common.models import ParameterTemplate

    part_type = ContentType.objects.get_for_model(Part)

    templates = list(
        ParameterTemplate.objects.filter(enabled=True)
        .filter(Q(model_type__isnull=True) | Q(model_type=part_type))
        .order_by('name')
    )

    names = [
        n.strip().casefold()
        for n in str(plugin_setting('PARAMETERS', '') or '').split(';')
        if n.strip()
    ]

    if not names:
        return templates

    # Template names are unique (case insensitive)
    by_name = {t.name.strip().casefold(): t for t in templates}

    return [by_name[n] for n in dict.fromkeys(names) if n in by_name]


def model_field_errors(model, field_name: str, value) -> list[str]:
    """Run the validators of a model field against a value."""
    field = model._meta.get_field(field_name)

    try:
        field.run_validators(value)
    except DjangoValidationError as exc:
        return list(exc.messages)

    return []


def find_company(name: str, role: str) -> tuple[Company | None, str | None]:
    """Find a company by name (case insensitive).

    Arguments:
        name: Company name
        role: 'manufacturer' or 'supplier'

    Returns:
        (company, error) - company is None if it does not exist (and error is None)
        or if the lookup is ambiguous / invalid (error is set)
    """
    flag = f'is_{role}'

    companies = Company.objects.filter(name__iexact=name)
    flagged = companies.filter(**{flag: True})

    count = flagged.count()

    if count == 1:
        return flagged.first(), None

    if count > 1:
        return None, str(_('Multiple companies named "{name}" exist')).format(name=name)

    if companies.exists():
        if plugin_setting('CREATE_MISSING_COMPANIES', False):
            # Will be flagged as manufacturer / supplier when the row is imported
            return companies.first(), None

        if role == 'manufacturer':
            msg = _('Company "{name}" exists, but is not marked as a manufacturer')
        else:
            msg = _('Company "{name}" exists, but is not marked as a supplier')

        return None, str(msg).format(name=name)

    return None, None


def get_or_create_company(name: str, role: str) -> Company:
    """Return the company for an import row, creating / flagging it if allowed."""
    flag = f'is_{role}'

    company, error = find_company(name, role)

    if error:
        raise ValueError(error)

    if company is None:
        if not plugin_setting('CREATE_MISSING_COMPANIES', False):
            raise ValueError(str(_('Company "{name}" does not exist')).format(name=name))

        company = Company(
            name=name,
            is_manufacturer=(role == 'manufacturer'),
            is_supplier=(role == 'supplier'),
            is_customer=False,
        )
        company.save()
        logger.info('part-import: created company %s (%s)', name, role)

    elif not getattr(company, flag):
        setattr(company, flag, True)
        company.save()

    return company


# --------------------------------------------------------------- serializers


class ImportCharField(serializers.CharField):
    """CharField which also accepts the native cell values of XLSX files (bool, int, float)."""

    def __init__(self, **kwargs):
        """Default to an optional, blank-able field."""
        kwargs.setdefault('required', False)
        kwargs.setdefault('allow_blank', True)
        kwargs.setdefault('allow_null', True)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        """Convert XLSX cell values to text."""
        if isinstance(data, (bool, int, float)):
            data = clean_text(data)

        return super().to_internal_value(data)


def _global_default(key: str):
    """Return a callable which reads a boolean global setting (used as field default)."""

    def _default():
        try:
            return bool(get_global_setting(key, False))
        except Exception:
            return False

    return _default


def _max_length(model, field: str):
    return model._meta.get_field(field).max_length


class PartFullImportSerializer(DataImportSerializerMixin, serializers.Serializer):
    """Serializer for one row of the combined part import."""

    class Meta:
        """Serializer metaclass."""

        model = PartFullImport
        fields = [
            'name',
            'description',
            'category',
            'component',
            'assembly',
            'purchasable',
            'trackable',
            'manufacturer',
            'mpn',
            'supplier',
            'sku',
            'link',
        ]

    # ------------------------------------------------------------------ Part
    name = ImportCharField(
        required=True,
        allow_blank=False,
        allow_null=False,
        max_length=_max_length(Part, 'name'),
        label=_('Name'),
        help_text=_('Part name'),
    )

    description = ImportCharField(
        max_length=_max_length(Part, 'description'),
        label=_('Description'),
        help_text=_('Part description'),
    )

    category = serializers.PrimaryKeyRelatedField(
        queryset=PartCategory.objects.all(),
        required=False,
        allow_null=True,
        label=_('Category'),
        help_text=_('Part category (optional - can be set as default value for all rows)'),
    )

    component = serializers.BooleanField(
        required=False, default=_global_default('PART_COMPONENT'), label=_('Component'),
        help_text=_('Can this part be used to build other parts?'),
    )

    assembly = serializers.BooleanField(
        required=False, default=_global_default('PART_ASSEMBLY'), label=_('Assembly'),
        help_text=_('Can this part be built from other parts?'),
    )

    purchasable = serializers.BooleanField(
        required=False, default=_global_default('PART_PURCHASEABLE'), label=_('Purchasable'),
        help_text=_('Can this part be purchased from external suppliers?'),
    )

    trackable = serializers.BooleanField(
        required=False, default=_global_default('PART_TRACKABLE'), label=_('Trackable'),
        help_text=_('Does this part have tracking for unique items?'),
    )

    # ----------------------------------------------------- Manufacturer Part
    manufacturer = ImportCharField(
        max_length=_max_length(Company, 'name'),
        label=_('Manufacturer'),
        help_text=_('Manufacturer company name (creates a Manufacturer Part)'),
    )

    mpn = ImportCharField(
        max_length=_max_length(ManufacturerPart, 'MPN'),
        label=_('MPN'),
        help_text=_('Manufacturer Part Number'),
    )

    # --------------------------------------------------------- Supplier Part
    supplier = ImportCharField(
        max_length=_max_length(Company, 'name'),
        label=_('Supplier'),
        help_text=_('Supplier company name (creates a Supplier Part)'),
    )

    sku = ImportCharField(
        max_length=_max_length(SupplierPart, 'SKU'),
        label=_('SKU'),
        help_text=_('Supplier stock keeping unit'),
    )

    link = ImportCharField(
        max_length=_max_length(SupplierPart, 'link'),
        label=_('Link'),
        help_text=_('URL of the supplier part'),
    )

    # ------------------------------------------------------------ parameters

    def get_fields(self):
        """Add one field per Parameter Template (matched to file columns by template name)."""
        fields = super().get_fields()

        try:
            templates = list(part_parameter_templates())
        except Exception:
            # Database not ready (e.g. during migrations / schema generation)
            templates = []

        for template in templates:
            help_text = str(_('Part parameter: {name}')).format(name=template.name)

            if template.units:
                help_text += f' [{template.units}]'
            elif template.checkbox:
                help_text += ' [TRUE / FALSE]'

            fields[f'{PARAMETER_PREFIX}{template.pk}'] = ImportCharField(
                max_length=500,
                label=template.name,
                help_text=help_text,
            )

        return fields

    def parameter_templates(self) -> dict:
        """Return {field_name: template} for the parameter fields of this serializer."""
        if not hasattr(self, '_parameter_templates'):
            self._parameter_templates = {
                f'{PARAMETER_PREFIX}{t.pk}': t for t in part_parameter_templates()
            }

        return self._parameter_templates

    # ------------------------------------------------------------ validation

    def validate(self, data):
        """Validate a complete row - Part, Manufacturer Part, Supplier Part and parameters."""
        data = super().validate(data)

        if self.instance is not None:
            raise serializers.ValidationError(
                _('Updating existing records is not supported by this importer')
            )

        if get_plugin() is None:
            raise serializers.ValidationError(_('The Part Import plugin is not active'))

        errors: dict[str, list[str]] = {}

        def error(field, msg):
            errors.setdefault(field, []).append(str(msg))

        # ---- Part
        name = clean_text(data.get('name'))
        data['name'] = name
        data['description'] = clean_text(data.get('description'))

        if name and not plugin_setting('ALLOW_DUPLICATE_NAMES', False):
            existing = Part.objects.filter(name__iexact=name).first()

            if existing:
                error('name', str(_('A part with this name already exists (ID {pk})')).format(pk=existing.pk))

        category = data.get('category')

        if category is not None and category.structural:
            error('category', _('Parts cannot be assigned to a structural category'))

        # ---- Manufacturer Part
        manufacturer = clean_text(data.get('manufacturer'))
        mpn = clean_text(data.get('mpn'))
        data['manufacturer'] = manufacturer
        data['mpn'] = mpn

        if mpn and not manufacturer:
            error('manufacturer', _('Manufacturer is required when MPN is provided'))

        if manufacturer and not mpn:
            error('mpn', _('MPN is required when Manufacturer is provided'))

        if manufacturer:
            company, msg = find_company(manufacturer, 'manufacturer')

            if msg:
                error('manufacturer', msg)
            elif company is None and not plugin_setting('CREATE_MISSING_COMPANIES', False):
                error('manufacturer', str(_('Manufacturer "{name}" does not exist')).format(name=manufacturer))

            if company is not None and mpn:
                existing = ManufacturerPart.objects.filter(manufacturer=company, MPN__iexact=mpn).first()

                if existing:
                    error(
                        'mpn',
                        str(_('Manufacturer part {mpn} already exists (part: {part})')).format(
                            mpn=existing.MPN, part=str(existing.part)
                        ),
                    )

        if mpn:
            for msg in model_field_errors(ManufacturerPart, 'MPN', mpn):
                error('mpn', msg)

        # ---- Supplier Part
        supplier = clean_text(data.get('supplier'))
        sku = clean_text(data.get('sku'))
        link = clean_text(data.get('link'))
        data['supplier'] = supplier
        data['sku'] = sku
        data['link'] = link

        if (sku or link) and not supplier:
            error('supplier', _('Supplier is required when SKU or Link is provided'))

        if supplier and not sku:
            error('sku', _('SKU is required when Supplier is provided'))

        if supplier:
            if not data.get('purchasable'):
                error('purchasable', _('Part must be purchasable to create a supplier part'))

            company, msg = find_company(supplier, 'supplier')

            if msg:
                error('supplier', msg)
            elif company is None and not plugin_setting('CREATE_MISSING_COMPANIES', False):
                error('supplier', str(_('Supplier "{name}" does not exist')).format(name=supplier))

            if company is not None and sku:
                existing = SupplierPart.objects.filter(supplier=company, SKU__iexact=sku).first()

                if existing:
                    error(
                        'sku',
                        str(_('Supplier part {sku} already exists (part: {part})')).format(
                            sku=existing.SKU, part=str(existing.part)
                        ),
                    )

        if link:
            for msg in model_field_errors(SupplierPart, 'link', link):
                error('link', msg)

        # ---- Parameters
        from django.contrib.contenttypes.models import ContentType

        from common.models import Parameter

        part_type = ContentType.objects.get_for_model(Part)

        for field_name, template in self.parameter_templates().items():
            value = clean_text(data.get(field_name))

            if not value:
                data[field_name] = ''
                continue

            if template.checkbox:
                parsed = parse_bool(value)

                if parsed is None:
                    error(field_name, _('Expected a boolean value (TRUE / FALSE)'))
                    continue

                value = 'True' if parsed else 'False'

            else:
                # Case-insensitive match against the template choices
                choices = template.get_choices()

                if choices and value not in choices:
                    for choice in choices:
                        if choice.lower() == value.lower():
                            value = choice
                            break

            data[field_name] = value

            parameter = Parameter(template=template, model_type=part_type, data=value)

            try:
                parameter.clean()
            except DjangoValidationError as exc:
                for msg in exc.messages:
                    error(field_name, msg)

        if errors:
            raise serializers.ValidationError(errors)

        return data

    # ---------------------------------------------------------------- saving

    def create(self, validated_data):
        """Create the Part, Manufacturer Part, Supplier Part and Parameters for one row.

        Raises ValueError on failure, which the importer stores against the row.
        """
        request = self.context.get('request')
        user = getattr(request, 'user', None)

        if plugin_setting('STAFF_ONLY', True) and user is not None:
            if not (user.is_staff or user.is_superuser):
                raise ValueError(str(_('Only staff users can run this import')))

        try:
            with transaction.atomic():
                return self._create(validated_data, user)
        except DjangoValidationError as exc:
            if hasattr(exc, 'message_dict'):
                msg = '; '.join(f'{k}: {", ".join(v)}' for k, v in exc.message_dict.items())
            else:
                msg = '; '.join(exc.messages)

            raise ValueError(msg)
        except ValueError:
            raise
        except Exception as exc:
            logger.exception('part-import: failed to import row')
            raise ValueError(f'{type(exc).__name__}: {exc}')

    def _create(self, data, user):
        from django.contrib.contenttypes.models import ContentType

        from common.models import Parameter

        if user is not None and not user.is_authenticated:
            user = None

        part = Part(
            name=data['name'],
            description=data.get('description') or '',
            category=data.get('category'),
            component=bool(data.get('component')),
            assembly=bool(data.get('assembly')),
            purchaseable=bool(data.get('purchasable')),
            trackable=bool(data.get('trackable')),
            creation_user=user,
        )
        part.save()

        manufacturer_part = None

        if data.get('manufacturer') and data.get('mpn'):
            manufacturer = get_or_create_company(data['manufacturer'], 'manufacturer')

            manufacturer_part = ManufacturerPart(
                part=part, manufacturer=manufacturer, MPN=data['mpn']
            )
            manufacturer_part.save()

        if data.get('supplier') and data.get('sku'):
            supplier = get_or_create_company(data['supplier'], 'supplier')

            supplier_part = SupplierPart(
                part=part,
                supplier=supplier,
                SKU=data['sku'],
                link=data.get('link') or None,
                manufacturer_part=manufacturer_part,
            )
            supplier_part.save()

        part_type = ContentType.objects.get_for_model(Part)

        for field_name, template in self.parameter_templates().items():
            value = data.get(field_name)

            if value in (None, ''):
                continue

            parameter = Parameter(
                template=template,
                model_type=part_type,
                model_id=part.pk,
                data=value,
                updated_by=user,
            )
            parameter.clean()
            parameter.save()

        logger.info('part-import: created part %s (pk=%s)', part.name, part.pk)

        return part

    def to_representation(self, instance):
        """Minimal representation of the created part."""
        if isinstance(instance, Part):
            return {'pk': instance.pk, 'name': instance.name}

        return super().to_representation(instance)


# ------------------------------------------------------------------ registry


def register_importer():
    """Register the serializer with the InvenTree importer registry.

    Plugin reloads re-import this module, which creates a new serializer class -
    remove any previously registered version first.
    """
    import importer.registry

    registry = importer.registry._serializer_registry
    name = PartFullImportSerializer.__name__

    registry.supported_serializers[:] = [
        s for s in registry.supported_serializers if s.__name__ != name
    ]

    registry.register(PartFullImportSerializer)
