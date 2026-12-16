from mcsm.services.server_service import ServerService, ServiceError


def test_list_servers_skips_server_removed_while_listing():
    svc = ServerService.__new__(ServerService)
    svc._managers = {"a": object(), "b": object()}

    def describe(name):
        if name == "a":
            svc._managers.pop("b", None)  # 一覧を回している最中に消された
            return {"name": "a"}
        raise ServiceError("not_found", "サーバーが見つかりません")

    svc.describe = describe
    assert svc.list_servers() == [{"name": "a"}]
