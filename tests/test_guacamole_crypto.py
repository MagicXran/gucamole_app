from backend.guacamole_crypto import GuacamoleCrypto


def test_build_rdp_connection_sets_transfer_disable_flags():
    connection = GuacamoleCrypto.build_rdp_connection(
        name="app_1",
        hostname="rdp.example.local",
        enable_drive=True,
        drive_path="/drive/portal_u1",
        disable_download=True,
        disable_upload=True,
    )

    params = connection["app_1"]["parameters"]
    assert params["enable-drive"] == "true"
    assert params["disable-download"] == "true"
    assert params["disable-upload"] == "true"


def test_build_rdp_connection_uses_ascii_client_and_user_space_drive_by_default():
    connection = GuacamoleCrypto.build_rdp_connection(
        name="app_neutral",
        hostname="rdp.example.local",
        enable_drive=True,
        drive_path="/drive/portal_u7",
    )

    params = connection["app_neutral"]["parameters"]
    assert params["client-name"] == "Workspace"
    assert params["drive-name"] == "UserSpace"
    assert params["client-name"].isascii() is True
    assert params["drive-name"].isascii() is True


def test_build_rdp_connection_accepts_explicit_neutral_client_name():
    connection = GuacamoleCrypto.build_rdp_connection(
        name="app_explicit",
        hostname="rdp.example.local",
        client_name="EngineeringWorkspace",
    )

    params = connection["app_explicit"]["parameters"]
    assert params["client-name"] == "EngineeringWorkspace"


def test_audio_input_can_be_enabled_without_audio_output():
    connection = GuacamoleCrypto.build_rdp_connection(
        name="app_2",
        hostname="rdp.example.local",
        enable_audio=False,
        enable_audio_input=True,
    )

    params = connection["app_2"]["parameters"]
    assert "enable-audio" not in params
    assert params["enable-audio-input"] == "true"


def test_normalize_clipboard_windows_enabled_unless_paste_is_disabled():
    enabled = GuacamoleCrypto.build_rdp_connection(
        name="app_paste_on",
        hostname="rdp.example.local",
        disable_paste=False,
    )["app_paste_on"]["parameters"]
    assert enabled["normalize-clipboard"] == "windows"
    assert "clipboard-crlf" not in enabled
    assert "disable-paste" not in enabled

    disabled = GuacamoleCrypto.build_rdp_connection(
        name="app_paste_off",
        hostname="rdp.example.local",
        disable_paste=True,
    )["app_paste_off"]["parameters"]
    assert disabled["disable-paste"] == "true"
    assert "normalize-clipboard" not in disabled
