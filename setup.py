import re
from pathlib import Path

import setuptools

HERE = Path(__file__).parent

long_description = (HERE / 'README.md').read_text(encoding='utf-8')
version = re.search(
    r"PLUGIN_VERSION = '([^']+)'",
    (HERE / 'inventree_part_import' / '__init__.py').read_text(encoding='utf-8'),
).group(1)

setuptools.setup(
    name='inventree-part-import',
    version=version,
    author='Cezary Ćwikowski',
    author_email='cwikowski.czarek123@gmail.com',
    description='InvenTree plugin: combined import of Part, Manufacturer Part, Supplier Part and Part Parameters from XLSX/CSV.',
    long_description=long_description,
    long_description_content_type='text/markdown',
    license='MIT',
    keywords=['inventree', 'plugin', 'import', 'xlsx', 'csv'],
    packages=setuptools.find_packages(exclude=['tests', 'tests.*']),
    classifiers=[
        'Programming Language :: Python :: 3',
        'License :: OSI Approved :: MIT License',
        'Operating System :: OS Independent',
        'Framework :: Django',
        'Framework :: InvenTree',
    ],
    python_requires='>=3.10',
    install_requires=[],
    entry_points={
        'inventree_plugins': [
            'PartImportPlugin = inventree_part_import.plugin:PartImportPlugin',
        ]
    },
)
