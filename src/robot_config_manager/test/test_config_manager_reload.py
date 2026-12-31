import os
import tempfile
import unittest
from types import SimpleNamespace

import rclpy
import yaml

from robot_config_manager.config_manager_node import ConfigManagerNode
from robot_interfaces.srv import GetLocation, GetLocationList, GetRoute


class TestConfigManagerAutoReload(unittest.TestCase):
    """Verify ConfigManagerNode reloads locations.yaml and routes.yaml when modified externally."""

    @classmethod
    def setUpClass(cls) -> None:
        if not rclpy.ok():
            rclpy.init()

    @classmethod
    def tearDownClass(cls) -> None:
        if rclpy.ok():
            rclpy.shutdown()

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.node = ConfigManagerNode()
        self.node.config_dir = self._tmpdir.name
        self.node.locations_file = os.path.join(self._tmpdir.name, 'locations.yaml')
        self.node.routes_file = os.path.join(self._tmpdir.name, 'routes.yaml')
        self.node.robot_config_file = os.path.join(self._tmpdir.name, 'robot_config.yaml')
        self.node._file_mtimes.clear()

        with open(self.node.locations_file, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'diem1': {'x': 1.0, 'y': 2.0, 'yaw': 0.5}}, f)
        with open(self.node.routes_file, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'patrol_route': ['diem1']}, f)

        self.node.locations = self.node.load_yaml(self.node.locations_file)
        self.node.routes = self.node.load_yaml(self.node.routes_file)

    def tearDown(self) -> None:
        self.node.destroy_node()
        self._tmpdir.cleanup()

    def test_get_route_reloads_when_routes_yaml_modified(self) -> None:
        req = GetRoute.Request()
        req.route_name = 'patrol_route'

        res1 = self.node.cb_get_route(req, GetRoute.Response())
        self.assertTrue(res1.success)
        self.assertEqual(list(res1.waypoints), ['diem1'])

        # Simulate external UI writing new patrol_route and bumping mtime
        with open(self.node.routes_file, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'patrol_route': ['diem2', 'diem3']}, f)
        stat = os.stat(self.node.routes_file)
        os.utime(self.node.routes_file, (stat.st_atime + 2.0, stat.st_mtime + 2.0))

        res2 = self.node.cb_get_route(req, GetRoute.Response())
        self.assertTrue(res2.success)
        self.assertEqual(list(res2.waypoints), ['diem2', 'diem3'])

    def test_get_location_and_list_reload_when_locations_yaml_modified(self) -> None:
        req_loc = GetLocation.Request()
        req_loc.name = 'diem1'
        res1 = self.node.cb_get_location(req_loc, GetLocation.Response())
        self.assertTrue(res1.success)
        self.assertAlmostEqual(res1.x, 1.0)

        # External UI updates diem1 and adds diem_moi
        with open(self.node.locations_file, 'w', encoding='utf-8') as f:
            yaml.safe_dump({
                'diem1': {'x': 9.5, 'y': -3.2, 'yaw': 1.57},
                'diem_moi': {'x': 4.0, 'y': 5.0, 'yaw': 0.0},
            }, f)
        stat = os.stat(self.node.locations_file)
        os.utime(self.node.locations_file, (stat.st_atime + 2.0, stat.st_mtime + 2.0))

        res2 = self.node.cb_get_location(req_loc, GetLocation.Response())
        self.assertTrue(res2.success)
        self.assertAlmostEqual(res2.x, 9.5)
        self.assertAlmostEqual(res2.y, -3.2)

        res_list = self.node.cb_get_location_list(
            SimpleNamespace(), GetLocationList.Response()
        )
        self.assertTrue(res_list.success)
        self.assertEqual(list(res_list.locations), ['diem1', 'diem_moi'])

    def test_invalid_yaml_keeps_cached_data(self) -> None:
        with open(self.node.routes_file, 'w', encoding='utf-8') as f:
            f.write('patrol_route: [unclosed')
        stat = os.stat(self.node.routes_file)
        os.utime(self.node.routes_file, (stat.st_atime + 2.0, stat.st_mtime + 2.0))

        req = GetRoute.Request()
        req.route_name = 'patrol_route'
        res = self.node.cb_get_route(req, GetRoute.Response())
        self.assertTrue(res.success)
        self.assertEqual(list(res.waypoints), ['diem1'])


if __name__ == '__main__':
    unittest.main()
