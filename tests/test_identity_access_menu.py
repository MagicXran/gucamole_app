from backend.identity_access import ADMIN_MENU_ITEMS, BASE_MENU_TREE, _build_menu_tree


def test_workbench_menu_contains_core_simulation_platform_entries():
    menu_tree = _build_menu_tree(False)
    workbench = next(group for group in menu_tree if group["key"] == "workbench")
    paths = [item["path"] for item in workbench["children"]]

    assert paths == ["/compute", "/my/workspace", "/my/bookings", "/cases"]
    workspace = next(item for item in workbench["children"] if item["key"] == "my-workspace")
    assert workspace["title"] == "用户空间"
    # SDK 中心空壳与单软件特化入口不再出现在默认导航中
    all_keys = {group["key"] for group in menu_tree}
    assert "sdk" not in all_keys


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
    admin_paths = [item["path"] for item in admin_group["children"]]

    assert admin_paths == paths
    assert len(BASE_MENU_TREE) == 1
