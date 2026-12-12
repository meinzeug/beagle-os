from html.parser import HTMLParser
from pathlib import Path


class Dashboard(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []
        self.feed((Path(__file__).resolve().parents[2] / "website" / "index.html").read_text())

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


def test_overview_shortcuts_have_workspace_destinations():
    elements = Dashboard().elements
    panels = {attrs["data-panel-section"] for _, attrs in elements if "data-panel-section" in attrs}
    shortcuts = [attrs["data-open-panel"] for _, attrs in elements if "data-open-panel" in attrs]
    assert {"inventory", "fleet_registry", "virtualization", "policies"} <= set(shortcuts)
    assert set(shortcuts) <= panels


def test_accessible_references_resolve_to_unique_targets():
    elements = Dashboard().elements
    ids = [attrs["id"] for _, attrs in elements if "id" in attrs]
    assert len(set(ids)) == len(ids)
    for tag, attrs in elements:
        for name in ("aria-controls", "aria-labelledby"):
            assert set(attrs.get(name, "").split()) <= set(ids)
        if tag == "use" and attrs.get("href", "").startswith("#"):
            assert attrs["href"][1:] in ids


def test_resource_meters_have_visible_labels():
    elements = Dashboard().elements
    meters = {a["id"] for tag, a in elements if tag == "progress" and a.get("id", "").startswith("host-")}
    labels = {a.get("for") for tag, a in elements if tag == "label"}
    assert meters == {"host-cpu", "host-memory", "host-storage"}
    assert meters <= labels
