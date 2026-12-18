import json

import pytest

from scripts.check_implementation import EXPECTED, check


@pytest.mark.parametrize("task", EXPECTED)
def test_detects_each_configuration_error(task):
    config = EXPECTED[task]
    assert check(task, "Decision\n" + json.dumps(config))["passed"] == 5
    for key in config:
        receipt = check(task, json.dumps({**config, key: "wrong"}))
        assert receipt == {"usable": True, "passed": 4, "changes": {key: config[key]}}


@pytest.mark.parametrize("answer", ["", "[]", "null", "{}", "no config",
                                    '{"payload":"raw","payload":"raw","pending":"hide",'
                                    '"false":"hide","true":"badge","error":"hide"}'])
def test_unusable_config_is_not_counted_as_repairable(answer):
    assert check("signing", answer) == {"usable": False, "passed": 0, "changes": None}
