from __future__ import annotations

import pytest

from signal_agent.config import Settings
from signal_agent.plan import plan_from_net, read_topology
from signal_agent.scenarios import build_scenario


@pytest.fixture(scope="session")
def build_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("build")


@pytest.fixture(scope="session")
def settings(build_dir, tmp_path_factory):
    return Settings(workers=1, build_dir=str(build_dir), results_dir=str(tmp_path_factory.mktemp("results")))


@pytest.fixture(scope="session")
def rules(settings):
    return settings.rules


@pytest.fixture(scope="session")
def single(build_dir):
    return build_scenario("single", build_dir=build_dir)


@pytest.fixture(scope="session")
def corridor(build_dir):
    return build_scenario("corridor", build_dir=build_dir)


@pytest.fixture(scope="session")
def grid(build_dir):
    return build_scenario("grid", build_dir=build_dir)


@pytest.fixture(scope="session")
def single_topo(single):
    return read_topology(single.net)


@pytest.fixture(scope="session")
def corridor_topo(corridor):
    return read_topology(corridor.net)


@pytest.fixture()
def single_plan(single, rules):
    return plan_from_net(single.net, rules)


@pytest.fixture()
def corridor_plan(corridor, rules):
    return plan_from_net(corridor.net, rules)
