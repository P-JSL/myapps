"""Verify that uninstall only removes the registration this installer owns."""
from pathlib import PureWindowsPath
import sys
import unittest
from unittest.mock import MagicMock, patch

from install import registry_update


class RegistryInstallationTests(unittest.TestCase):
    def test_legacy_uninstall_checks_the_current_manifest(self):
        manifest = PureWindowsPath(r"C:\Users\Fixture\AppData\Local\MyVideoApp\Antivirus\chrome-com.myvideoapp.antivirus.json")
        registered = manifest.parent.parent / "Antivirus Helper" / "com.myvideoapp.antivirus.json"
        winreg = MagicMock()
        with patch.dict(sys.modules, {"winreg": winreg}):
            winreg.QueryValueEx.return_value = (str(registered), winreg.REG_SZ)
            registry_update("chrome", manifest, uninstall=True)
            winreg.DeleteKey.assert_not_called()
            winreg.QueryValueEx.return_value = (str(manifest), winreg.REG_SZ)
            registry_update("chrome", manifest, uninstall=True)
            winreg.DeleteKey.assert_called_once_with(
                winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\NativeMessagingHosts\com.myvideoapp.antivirus"
            )


if __name__ == "__main__":
    unittest.main()
