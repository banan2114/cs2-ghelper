"""Updater checks using LuaJIT, temporary files, and mocked asynchronous HTTP."""
import pathlib
import tempfile
import unittest

from lupa.luajit21 import LuaRuntime

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'grenade_helper.lua').read_text()
CORE = SOURCE.split('-- >>> updater core', 1)[1].split('-- <<< updater core', 1)[0]
CORE = CORE.replace('local UPDATE_PATH = "C:/metamod/scripts/grenade_helper.lua"', 'local UPDATE_PATH = TEST_PATH')


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = pathlib.Path(self.temp.name) / 'grenade_helper.lua'
        self.path.write_text(SOURCE)
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua.globals().TEST_PATH = str(self.path)
        self.api = self.lua.execute('''
            local notifications, requests = {}, {}
            local now = 100
            local globals = {realtime=function() return now end}
            local client = {notify=function(_, text) notifications[#notifications+1]=text end}
            local auto_update = {get=function() return true end}
            local http = {get=function(url, cb, options)
                requests[#requests+1] = {url=url, callback=cb, options=options}
                return #requests
            end}
        ''' + CORE + '''
            return {
                check=update_check, newer=update_is_newer, header=update_header,
                install=update_install, read=update_read,
                respond=function(i,r) requests[i].callback(r) end,
                request_count=function() return #requests end,
                request_url=function(i) return requests[i].url end,
                notify_count=function() return #notifications end,
                notification=function() return notifications[#notifications] end,
                pending=function() return update_pending end,
                advance=function(seconds) now=now+seconds; update_expire(now) end,
                installed=function() return update_installed end,
                deny_auto=function() auto_update.get=function() return false end end,
            }
        ''')
        self.response = self.lua.table_from
        self.new_source = SOURCE.replace('-- @version: 1.0.9', '-- @version: 1.0.10', 1).replace(
            'local UPDATE_VERSION = "1.0.9"', 'local UPDATE_VERSION = "1.0.10"', 1)

    def test_repository_version_files_are_consistent(self):
        version = (ROOT / 'version.txt').read_text().strip()
        self.assertEqual(self.api['header'](SOURCE), version)
        self.assertIn('local UPDATE_VERSION = "' + version + '"', SOURCE)

    def test_version_comparison(self):
        newer = self.api['newer']
        self.assertTrue(newer('1.10.0', '1.9.99'))
        self.assertTrue(newer('2.0.0', '1.99.99'))
        self.assertFalse(newer('1.0.0', '1.0.0'))
        self.assertFalse(newer('0.9.0', '1.0.0'))
        self.assertFalse(newer('1.0.1-dev', '1.0.0'))

    def test_automatic_check_reports_start_and_up_to_date(self):
        self.api['check'](False)
        self.assertIn('Checking for updates', self.api['notification']())
        self.api['respond'](1, self.response({'ok': True, 'status': 200, 'body': '1.0.9'}))
        self.assertIn('installed 1.0.9, latest 1.0.9', self.api['notification']())

    def test_automatic_check_reports_http_error(self):
        self.api['check'](False)
        self.api['respond'](1, self.response({'ok': False, 'status': 0, 'error': 'timeout'}))
        self.assertIn('timeout', self.api['notification']())
        self.assertFalse(self.api['pending']())

    def test_download_and_install_with_backup(self):
        self.api['check'](True)
        self.api['check'](True)
        self.assertEqual(self.api['request_count'](), 1)
        self.api['respond'](1, self.response({'ok': True, 'status': 200, 'body': '1.0.10\n'}))
        self.assertEqual(self.api['request_count'](), 2)
        self.assertIn('https://raw.githubusercontent.com/', self.api['request_url'](1))
        self.assertIn('/version.txt?check=', self.api['request_url'](1))
        self.assertIn('/grenade_helper.lua?check=', self.api['request_url'](2))
        self.assertEqual(self.api['request_url'](1).split('?')[1], self.api['request_url'](2).split('?')[1])
        self.assertIn('found; downloading', self.api['notification']())
        self.api['respond'](2, self.response({'ok': True, 'status': 200, 'body': self.new_source}))
        self.assertTrue(self.api['installed']())
        self.assertIn('Reload the script', self.api['notification']())
        self.assertEqual(self.path.read_text(), self.new_source)
        self.assertEqual(pathlib.Path(str(self.path) + '.update.bak').read_text(), SOURCE)

    def test_retry_uses_fresh_cache_key(self):
        self.api['check'](True)
        first = self.api['request_url'](1)
        self.api['respond'](1, self.response({'ok': True, 'status': 200, 'body': '1.0.9'}))
        self.api['check'](True)
        self.assertNotEqual(first, self.api['request_url'](2))

    def test_timeout_allows_retry_and_ignores_late_response(self):
        self.api['check'](True)
        self.api['advance'](31)
        self.assertFalse(self.api['pending']())
        self.assertIn('version check timed out', self.api['notification']())
        self.api['check'](True)
        self.assertTrue(self.api['pending']())
        self.assertEqual(self.api['request_count'](), 2)
        self.api['respond'](1, self.response({'ok': True, 'status': 200, 'body': '1.0.10'}))
        self.assertEqual(self.api['request_count'](), 2)
        self.assertTrue(self.api['pending']())
        self.api['respond'](2, self.response({'ok': True, 'status': 200, 'body': '1.0.10'}))
        self.assertEqual(self.api['request_count'](), 3)
        self.api['respond'](3, self.response({'ok': True, 'status': 200, 'body': self.new_source}))
        self.assertTrue(self.api['installed']())

    def test_download_timeout_and_late_callback(self):
        self.api['check'](True)
        self.api['respond'](1, self.response({'ok': True, 'status': 200, 'body': '1.0.10'}))
        self.api['advance'](31)
        self.assertIn('script download timed out', self.api['notification']())
        self.api['respond'](2, self.response({'ok': True, 'status': 200, 'body': self.new_source}))
        self.assertFalse(self.api['installed']())
        self.assertEqual(self.path.read_text(), SOURCE)

    def test_pending_button_shows_phase_and_deadline(self):
        self.api['check'](True)
        self.api['advance'](4)
        self.api['check'](True)
        self.assertIn('waiting for version check', self.api['notification']())
        self.assertIn('26s', self.api['notification']())
        self.assertEqual(self.api['request_count'](), 1)

    def test_bad_response_and_modified_script_do_not_replace(self):
        self.api['check'](True)
        self.api['respond'](1, self.response({'ok': True, 'status': 200, 'body': '1.0.10'}))
        self.path.write_text(SOURCE + '\n-- edited while downloading\n')
        self.api['respond'](2, self.response({'ok': True, 'status': 200, 'body': self.new_source}))
        self.assertFalse(self.api['installed']())
        self.assertIn('changed during download', self.api['notification']())
        self.assertTrue(self.path.read_text().endswith('-- edited while downloading\n'))

    def test_invalid_code_and_unexpected_version_rejected(self):
        original = self.path.read_text()
        wrong = self.api['install'](self.new_source, '1.0.11', original)
        self.assertFalse(wrong[0])
        invalid = '-- @name: Grenade Helper\n-- @version: 1.0.10\n' + ('-- pad\n' * 20) + 'not lua !'
        result = self.api['install'](invalid, '1.0.10', original)
        self.assertFalse(result[0])
        self.assertEqual(self.path.read_text(), original)

    def test_disabled_auto_stops_download(self):
        self.api['check'](False)
        self.api['deny_auto']()
        self.api['respond'](1, self.response({'ok': True, 'status': 200, 'body': '1.0.10'}))
        self.assertEqual(self.api['request_count'](), 1)
        self.assertFalse(self.api['pending']())
        self.assertEqual(self.path.read_text(), SOURCE)

    def test_failed_replace_restores_script(self):
        self.lua.execute('''local rename = os.rename
            os.rename = function(from, to)
                if from == TEST_PATH .. '.update.tmp' then return nil, 'failure' end
                return rename(from, to)
            end''')
        result = self.api['install'](self.new_source, '1.0.10', SOURCE)
        self.assertFalse(result[0])
        self.assertEqual(self.path.read_text(), SOURCE)


if __name__ == '__main__':
    unittest.main()
