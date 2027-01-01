from backend.identity_access import ADMIN_MENU_ITEMS, BASE_MENU_TREE, _build_menu_tree


def test_workbench_and_sdk_menus_match_simulation_platform_layout():
    menu_tree = _build_menu_tree(False)
    group_keys = [group["key"] for group in menu_tree]
    assert group_keys == ["workbench", "sdk"]

    workbench = next(group for group in menu_tree if group["key"] == "workbench")
    assert [item["path"] for item in workbench["children"]] == [
        "/compute",
        "/apps",
        "/my/workspace",
        "/my/bookings",
        "/cases",
    ]
    compute_item = next(item for item in workbench["children"] if item["key"] == "compute-hub")
    assert compute_item["title"] == "仿真资源"
    apps_item = next(item for item in workbench["children"] if item["key"] == "simulation-apps")
    assert apps_item["title"] == "仿真 App"

    sdk_group = next(group for group in menu_tree if group["key"] == "sdk")
    assert sdk_group["title"] == "仿真 SDK"
    assert [item["path"] for item in sdk_group["children"]] == [
        "/sdk/platform",
        "/sdk/simulation-app",
    ]


def test_admin_menu_uses_consolidated_four_workbench_layout():
    paths = [item["path"] for item in ADMIN_MENU_ITEMS]

    assert paths == [
        "/admin/resources",
        "/admin/operations",
        "/admin/access",
        "/admin/insights",
    ]
    assert "/admin/vscode-policies" not in paths

    admin_group = next(group for group in _build_menu_tree(True) if group["key"] == "admin")
    assert [item["path"] for item in admin_group["children"]] == paths
    assert len(BASE_MENU_TREE) == 2
