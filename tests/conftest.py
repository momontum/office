import pytest

from smoke_gatekeeper import run_self_hosted_smoke_gate


@pytest.fixture(scope="session")
def smoke_report():
    # Historical milestone tests all inspect the same full set of live checks.
    return run_self_hosted_smoke_gate()


@pytest.fixture(scope="session", autouse=True)
def isolated_preferences(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("MOMONTUM_CFG_PATH", str(tmp_path_factory.mktemp("office") / "preferences.json"))
        yield
