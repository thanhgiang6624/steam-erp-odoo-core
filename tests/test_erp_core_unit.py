"""Standalone host unit tests for Project 1 (syntax, XML, manifest, RBAC CSV, utils)."""

import ast
import csv
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
import xml.etree.ElementTree as ET


REPO_ROOT = Path(__file__).resolve().parents[1]
_STANDALONE_ADDON = REPO_ROOT / 'addons' / 'steam_erp_core'
ADDON_DIR = _STANDALONE_ADDON if _STANDALONE_ADDON.exists() else Path(__file__).resolve().parents[2] / 'project-1-odoo-core' / 'addons' / 'steam_erp_core'


def _load_erp_utils():
    utils_path = ADDON_DIR / 'models' / 'erp_utils.py'
    spec = importlib.util.spec_from_file_location('erp_utils_standalone', utils_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_controller_class():
    """Import controllers/erp_api.py with lightweight odoo stubs for static helper testing."""
    odoo_mod = types.ModuleType('odoo')
    odoo_mod.http = types.ModuleType('odoo.http')
    odoo_mod.http.Controller = object
    odoo_mod.http.Response = dict
    odoo_mod.http.request = None
    odoo_mod.http.route = lambda *args, **kwargs: (lambda fn: fn)

    exc_mod = types.ModuleType('odoo.exceptions')
    exc_mod.UserError = Exception
    exc_mod.ValidationError = Exception

    pkg_mod = types.ModuleType('steam_erp_core')
    models_mod = types.ModuleType('steam_erp_core.models')
    models_mod.erp_utils = _load_erp_utils()

    sys.modules['odoo'] = odoo_mod
    sys.modules['odoo.http'] = odoo_mod.http
    sys.modules['odoo.exceptions'] = exc_mod
    sys.modules['steam_erp_core'] = pkg_mod
    sys.modules['steam_erp_core.models'] = models_mod

    ctrl_path = ADDON_DIR / 'controllers' / 'erp_api.py'
    spec = importlib.util.spec_from_file_location(
        'steam_erp_core.controllers.erp_api',
        ctrl_path,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SteamErpApiController


class TestProject1Standalone(unittest.TestCase):
    """Validates Python AST, Odoo XML/CSV structure, RBAC, and helper functions."""

    def test_all_python_files_parse_cleanly(self):
        py_files = list(ADDON_DIR.rglob('*.py'))
        self.assertGreaterEqual(len(py_files), 10)
        for py_file in py_files:
            source = py_file.read_text(encoding='utf-8')
            ast.parse(source, filename=str(py_file))

    def test_all_xml_files_well_formed_and_seed_contains_both_pos(self):
        xml_files = list(ADDON_DIR.rglob('*.xml'))
        self.assertGreaterEqual(len(xml_files), 6)
        for xml_file in xml_files:
            ET.parse(xml_file)

        seed_tree = ET.parse(ADDON_DIR / 'data' / 'seed_data.xml')
        record_ids = {rec.attrib.get('id') for rec in seed_tree.findall('.//record')}
        self.assertIn('po_2026_0031', record_ids)
        self.assertIn('grn_wh_in_00045', record_ids)
        self.assertIn('po_2026_0032', record_ids)
        self.assertIn('grn_wh_in_00046', record_ids)

    def test_manifest_loads_security_before_access_csv(self):
        manifest = ast.literal_eval((ADDON_DIR / '__manifest__.py').read_text(encoding='utf-8'))
        data_files = manifest['data']
        self.assertIn('security/steam_erp_security.xml', data_files)
        self.assertIn('security/ir.model.access.csv', data_files)
        self.assertLess(
            data_files.index('security/steam_erp_security.xml'),
            data_files.index('security/ir.model.access.csv'),
        )
        for rel_path in data_files:
            self.assertTrue((ADDON_DIR / rel_path).exists(), f'Missing manifest file: {rel_path}')

    def test_rbac_security_groups_and_least_privilege_access_csv(self):
        sec_tree = ET.parse(ADDON_DIR / 'security' / 'steam_erp_security.xml')
        group_ids = {
            rec.attrib.get('id')
            for rec in sec_tree.findall(".//record[@model='res.groups']")
        }
        expected_groups = {
            'group_steam_erp_admission',
            'group_steam_erp_instructor',
            'group_steam_erp_warehouse',
            'group_steam_erp_accountant',
            'group_steam_erp_manager',
        }
        self.assertEqual(group_ids, expected_groups)

        with (ADDON_DIR / 'security' / 'ir.model.access.csv').open(encoding='utf-8', newline='') as fh:
            rows = list(csv.DictReader(fh))

        self.assertGreaterEqual(len(rows), 12)
        for row in rows:
            if row['group_id:id'] == 'base.group_user':
                self.assertEqual(row['perm_read'], '1')
                self.assertEqual(row['perm_write'], '0')
                self.assertEqual(row['perm_create'], '0')
                self.assertEqual(row['perm_unlink'], '0')
            elif row['group_id:id'] != 'group_steam_erp_manager':
                self.assertIn(row['group_id:id'], expected_groups)

    def test_erp_utils_headers_and_env_resolution(self):
        utils = _load_erp_utils()
        old_secret = os.environ.get('INTERNAL_SERVICE_SECRET')
        try:
            os.environ['INTERNAL_SERVICE_SECRET'] = 'unit_test_secret_123'
            headers = utils.build_internal_headers(idempotency_key='KEY-01')
            self.assertEqual(headers['X-Internal-Api-Key'], 'unit_test_secret_123')
            self.assertEqual(headers['X-Idempotency-Key'], 'KEY-01')
            self.assertTrue(utils.utc_now_iso().endswith('Z'))
        finally:
            if old_secret is None:
                os.environ.pop('INTERNAL_SERVICE_SECRET', None)
            else:
                os.environ['INTERNAL_SERVICE_SECRET'] = old_secret

    def test_controller_numeric_validation_helper(self):
        ctrl = _load_controller_class()
        val, err = ctrl._parse_non_negative_float(5000000, 'tuition_fee', allow_zero=True)
        self.assertEqual(val, 5000000.0)
        self.assertIsNone(err)

        val, err = ctrl._parse_non_negative_float('abc', 'tuition_fee')
        self.assertIsNone(val)
        self.assertEqual(err['field'], 'tuition_fee')

        val, err = ctrl._parse_non_negative_float(-10, 'paid_amount')
        self.assertIsNone(val)
        self.assertIsNotNone(err)

        val, err = ctrl._parse_non_negative_float(0, 'amount', allow_zero=False)
        self.assertIsNone(val)
        self.assertIsNotNone(err)

        val, err = ctrl._parse_non_negative_float(True, 'amount')
        self.assertIsNone(val)
        self.assertIsNotNone(err)


if __name__ == '__main__':
    unittest.main()
