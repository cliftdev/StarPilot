"""The comma four's way back to the previous version, in the truck: it has no power with the key off, so the key is on and "Force Off-road" comes first."""
from unittest.mock import Mock, patch

from openpilot.selfdrive.ui.mici.layouts.settings import software
from openpilot.system.ui.widgets import Widget


def test_restore_button_comes_back_once_the_device_is_offroad():
  owner = Mock(); owner.available.return_value = True; owner.detail.return_value = ""
  offroad = False
  with patch.object(software.EngagedConfirmationButton, "__init__", lambda self, *a, **k: Widget.__init__(self)), \
       patch.object(software.EngagedConfirmationButton, "_update_state", lambda self: None), \
       patch.object(software.DirectUpdateButton, "set_value", lambda self, value: None, create=True), \
       patch.object(software.gui_app, "texture", return_value=Mock()), \
       patch.object(type(software.ui_state), "is_offroad", lambda self: offroad):
    button = software.DirectUpdateButton(owner, "rollback")
    button._update_state()  # the page is open with the key on
    assert not button.is_visible
    offroad = True          # "Force Off-road"; the page doesn't update a hidden button
    assert button.is_visible
