from dataclasses import dataclass, field

import pytest
from tidewater_toolkit import settings as kit
from tidewater_toolkit.settings import SettingsError


@dataclass(frozen=True)
class Demo:
    name: str = "demo"
    days: int = 7
    on: bool = False
    regions: tuple[str, ...] = ("us-east-1",)
    keys: dict[str, str] = field(default_factory=dict)


def must_be_lowercase(s: Demo) -> None:
    if s.name != s.name.lower():
        raise SettingsError("name must be lowercase")


def test_defaults_without_a_file():
    assert kit.load(Demo, environ={}) == Demo()


def test_file_flat_or_grouped(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text('name = "x"\n[time]\ndays = 30\n[where]\nregions = ["eu-west-1"]\nkeys = {eu-west-1 = "k"}\n')
    s = kit.load(Demo, f, environ={})
    assert (s.name, s.days, s.regions, s.keys) == ("x", 30, ("eu-west-1",), {"eu-west-1": "k"})


def test_file_named_by_a_variable(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text("days = 3\n")
    assert kit.load(Demo, file_env="DEMO_SETTINGS", environ={"DEMO_SETTINGS": str(f)}).days == 3


def test_environment_overrides_the_file(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text('name = "file"\ndays = 3\n')
    env = {"DEMO_NAME": "env", "DEMO_REGIONS": "us-east-1, eu-west-1", "DEMO_ON": "true",
           "DEMO_KEYS": '{"us-east-1": "k"}', "OTHER_DAYS": "9"}
    s = kit.load(Demo, f, env_prefix="DEMO_", environ=env)
    assert (s.name, s.days, s.on, s.regions, s.keys) == ("env", 3, True, ("us-east-1", "eu-west-1"), {"us-east-1": "k"})


@pytest.mark.parametrize("data, message", [
    ({"nope": 1}, "unknown setting 'nope'"),
    ({"days": "7"}, "days must be a whole number"),
    ({"days": True}, "days must be a whole number"),
    ({"on": 1}, "on must be true or false"),
    ({"name": 3}, "name must be text"),
    ({"regions": "us-east-1"}, "regions must be a list of text values"),
    ({"keys": []}, "keys must be a table"),
    (5, "the settings must be a table of names and values, not a whole number"),
])
def test_plain_errors(data, message):
    with pytest.raises(SettingsError, match=message):
        kit.from_dict(Demo, data)


@pytest.mark.parametrize("env, message", [
    ({"DEMO_DAYS": "seven"}, "DEMO_DAYS must be a whole number"),
    ({"DEMO_ON": "maybe"}, "DEMO_ON must be true or false"),
    ({"DEMO_KEYS": "{"}, "DEMO_KEYS must be a JSON object"),
])
def test_plain_errors_from_the_environment(env, message):
    with pytest.raises(SettingsError, match=message):
        kit.load(Demo, env_prefix="DEMO_", environ=env)


def test_the_tools_own_checks_run_last(tmp_path):
    with pytest.raises(SettingsError, match="lowercase"):
        kit.load(Demo, env_prefix="DEMO_", environ={"DEMO_NAME": "X"}, validate=must_be_lowercase)
    with pytest.raises(SettingsError, match="not found"):
        kit.load(Demo, tmp_path / "missing.toml", environ={})
    (tmp_path / "bad.toml").write_text("= x")
    with pytest.raises(SettingsError, match="not valid TOML"):
        kit.load(Demo, tmp_path / "bad.toml", environ={})


def test_to_dict_is_plain_json():
    assert kit.to_dict(Demo()) == {"name": "demo", "days": 7, "on": False, "regions": ["us-east-1"], "keys": {}}


def test_grouped_settings_and_environment_over_a_base(tmp_path):
    path = tmp_path / "demo.toml"
    path.write_text("[group]\ndays = 3\n", encoding="utf-8")
    data = kit.flatten(kit.read_toml(path), set(kit.kinds(Demo)))
    assert data == {"days": 3}
    overrides = kit.from_env(Demo, "DEMO_", {"DEMO_REGIONS": "east, west"})
    assert kit.coerce(Demo, overrides) == {"regions": ("east", "west")}
    base = Demo(name="custom")
    actual = kit.from_dict(Demo, data | overrides, base=base, validate=must_be_lowercase)
    assert actual == Demo(name="custom", days=3, regions=("east", "west"))
    assert base.days == 7
