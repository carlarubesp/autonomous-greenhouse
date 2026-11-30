from conftest import load_service_module


def test_services_load_with_repository_config() -> None:
    analyzer = load_service_module("analyzer", "analyzer")
    planner = load_service_module("planner", "planner")

    assert analyzer.topics.analyzer_command == "greenhouse/analyzer/command"
    assert planner.thresholds["ph"]["ideal"] == 6.0
