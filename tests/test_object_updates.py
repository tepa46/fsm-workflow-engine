import json

from fsm_workflow_engine.cli import main


def test_cli_renames_same_cat_and_refreshes_nested_references(tmp_path, capsys):
    config = tmp_path / "cats.yaml"
    config.write_text(
        """\
classes:
  - id: cat
    title: Cat
    parameters:
      - {id: name, title: Name, type: string}
      - {id: nickname, title: Nickname, type: string, default: Kitty}
  - id: carrier
    title: Carrier
    parameters:
      - {id: pet, title: Pet, type: cat}
  - id: room
    title: Room
    parameters:
      - {id: carriers, title: Carriers, type: 'list[carrier]'}
objects:
  - {id: cat-1, class: cat, values: {name: Cat1, nickname: null}}
  - {id: carrier-1, class: carrier, values: {pet: cat-1}}
  - {id: room-1, class: room, values: {carriers: [carrier-1]}}
users:
  - {id: owner, name: Owner, roles: []}
""",
        encoding="utf-8",
    )

    assert main([
        "--config", str(config), "run", "snapshot", 'update:owner:cat-1:name:"Cat2"', "snapshot",
    ]) == 0
    output = json.loads(capsys.readouterr().out)
    before, update, after = output["steps"]
    assert update["result"] == "accepted"
    assert update["object_id"] == "cat-1"
    assert update["parameter_changes"] == {"name": {"before": "Cat1", "after": "Cat2"}}
    before_objects = {obj["id"]: obj for obj in before["objects"]}
    after_objects = {obj["id"]: obj for obj in after["objects"]}
    assert before_objects.keys() == after_objects.keys()
    assert before_objects["cat-1"]["values"] == {"name": "Cat1"}
    assert after_objects["cat-1"]["values"] == {"name": "Cat2"}
    nested = after_objects["room-1"]["values"]["carriers"][0]["values"]["pet"]
    assert nested["object_id"] == "cat-1"
    assert nested["values"] == {"name": "Cat2"}
