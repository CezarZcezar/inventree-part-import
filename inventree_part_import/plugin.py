"""Part Import plugin for InvenTree.

Adds a new model type to Admin Center > Data Import, which creates in one go:

- Part (name, description, component, assembly, purchasable, trackable)
- Manufacturer Part (manufacturer, MPN)
- Supplier Part (supplier, SKU, link)
- Part Parameters (one column per existing Parameter Template, matched by name)

The standard InvenTree import workflow is used: upload -> column mapping ->
preview / edit / validate rows -> accept rows.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy as _

from plugin import InvenTreePlugin
from plugin.mixins import SettingsMixin

from . import PLUGIN_VERSION


class PartImportPlugin(SettingsMixin, InvenTreePlugin):
    """Import parts together with manufacturer parts, supplier parts and parameters."""

    NAME = 'PartImport'
    SLUG = 'part-import'
    TITLE = _('Part Import (Part + Manufacturer Part + Supplier Part + Parameters)')
    DESCRIPTION = _(
        'Adds a combined Part / Manufacturer Part / Supplier Part / Parameter import '
        'to Admin Center > Data Import'
    )
    VERSION = PLUGIN_VERSION
    AUTHOR = 'Cezary Ćwikowski'
    PUBLISH_DATE = '2026-11-29'
    LICENSE = 'MIT'
    MIN_VERSION = '1.2.0'

    SETTINGS = {
        'PARAMETERS': {
            'name': _('Imported parameters'),
            'description': _(
                'Names of the parameter templates available in the import, separated by semicolons. '
                'Leave empty to offer all part parameter templates'
            ),
            'default': 'Pochodzi z UE; Kraj pochodzenia; Identyfikator kontroli obrotu',
        },
        'CREATE_MISSING_COMPANIES': {
            'name': _('Create missing companies'),
            'description': _(
                'Create a new manufacturer / supplier company if no company with the given name exists. '
                'If disabled, the row is reported as invalid'
            ),
            'validator': bool,
            'default': False,
        },
        'ALLOW_DUPLICATE_NAMES': {
            'name': _('Allow duplicate part names'),
            'description': _(
                'Allow importing a part whose name is identical to an existing part. '
                'If disabled, such rows are reported as invalid (protects against importing a file twice)'
            ),
            'validator': bool,
            'default': False,
        },
        'STAFF_ONLY': {
            'name': _('Staff users only'),
            'description': _('Only staff users (Admin Center access) can accept rows of this import'),
            'validator': bool,
            'default': True,
        },
    }

    def __init__(self, *args, **kwargs):
        """Register the import serializer with the InvenTree data importer."""
        super().__init__(*args, **kwargs)

        from .importer import register_importer

        register_importer()
