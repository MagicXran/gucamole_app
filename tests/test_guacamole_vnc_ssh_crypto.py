from backend.guacamole_crypto import GuacamoleCrypto


def test_build_vnc_and_ssh_connections_match_guacamole_contract():
    vnc = GuacamoleCrypto.build_vnc_connection(
        name="linux_app_12",
        hostname="vnc-proxy",
        port=5900,
        password="secret",
        color_depth=24,
        disable_copy=True,
        disable_paste=False,
    )
    assert vnc["linux_app_12"]["protocol"] == "vnc"
    params = vnc["linux_app_12"]["parameters"]
    assert params["hostname"] == "vnc-proxy"
    assert params["port"] == "5900"
    assert params["color-depth"] == "24"
    assert params["disable-copy"] == "true"
    assert "disable-paste" not in params

    ssh = GuacamoleCrypto.build_ssh_connection(
        name="linux_tui_15",
        hostname="ssh-proxy",
        port=2222,
        username="simuser",
        command="/opt/app/cli",
    )
    assert ssh["linux_tui_15"]["protocol"] == "ssh"
    ssh_params = ssh["linux_tui_15"]["parameters"]
    assert ssh_params["hostname"] == "ssh-proxy"
    assert ssh_params["port"] == "2222"
    assert ssh_params["username"] == "simuser"
    assert ssh_params["command"] == "/opt/app/cli"
