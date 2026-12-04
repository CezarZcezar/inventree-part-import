"""InvenTree Part Import plugin.

Imports Part + Manufacturer Part + Supplier Part + Part Parameters
from a single XLSX / CSV file, using the built-in Data Import workflow.
"""

import importlib.util

PLUGIN_VERSION = '1.1.0'
__version__ = PLUGIN_VERSION

__all__ = ['PLUGIN_VERSION']

# The plugin class can only be imported inside an InvenTree environment
if importlib.util.find_spec('InvenTree') is not None:
    from .plugin import PartImportPlugin  # noqa: E402,F401

    __all__.append('PartImportPlugin')
