"""Exercise the real CLI on a synthetic fixture. No human approvals or native validation."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path

from prepare_reporting_demo import seed_project
from seh.cli import main
from seh.inspection import hashes

# Reviewed test fixture IDs. Never select a production model element by list order.
SCENARIO = {
    "OA": ("d49881fb-9cae-49aa-b6d4-aab32f0e6fb9", "Review a past observation",
           ["--create-owner", "Observer", "--actor", "--owner-parent", "034cb99b-c9ff-4505-99dd-4258bf624bf5"]),
    "SA": ("1a77f170-1590-40c5-8b88-2bae9f746c59", "Present a saved observation",
           ["--owner", "df51bf41-b0f7-4c14-9b0a-0065e09438d6"]),
    "LA": ("98b79e49-c14f-4d87-ae36-08eaf0be94b1", "Retrieve the original observation",
           ["--create-owner", "Observation archive", "--owner-parent", "324a21e8-c454-4683-a878-b2fd94252a90"]),
    "PA": ("105d39ce-f788-42bf-a90e-1c383b18a679", "Read the saved observation record",
           ["--create-owner", "Record reader software", "--owner-parent", "2c36d74a-adeb-45bb-b93e-204c61b63174"]),
}


def exercise(destination):
    root, _ = seed_project(destination)
    before = hashes(root / "model")
    statement = "I need to review my original observation after saving it."
    (root / "scenario.txt").write_text(statement, encoding="utf-8")

    def invoke(*arguments):
        output = StringIO()
        with redirect_stdout(output):
            code = main([*arguments, "--project-root", str(root), "--json"])
        if code:
            raise RuntimeError(f"{arguments[0]} failed. {output.getvalue()[-1000:]}")
        return json.loads(output.getvalue())

    invoke("capture-need", "--id", "RECALL", "--statement", statement,
           "--locator", "scenario.txt", "--kind", "document",
           "--requirement", "The system shall present the original saved observation on request.",
           "--criterion", "Save an observation, retrieve it and compare the displayed content with the original.",
           "--output", "needs/recall.json")
    source = []
    inputs = ["--records", "needs/recall.json"]
    for layer, (parent, name, owner) in SCENARIO.items():
        request = f"Synthetic {layer} integration test for {name}"
        plan = invoke("plan-layer", "plan-" + layer, "--request", request, "--layer", layer,
                      "--requirement", "REQ-RECALL", "--parent", parent, "--name", name,
                      "--description", "Candidate design for the synthetic recall scenario.",
                      *owner, *source, *inputs)
        frozen = plan["inputs"]
        run = invoke("run-workflow", "apply-" + layer, "--request", request,
                     "--records", frozen + "/evidence.json", "--proposal", frozen + "/proposal.json",
                     "--destination", "recall-" + layer, "--allow-draft", *source)
        if run["status"] != "experiment_applied" or run["human_review"] != "pending":
            raise RuntimeError("Expected an unreviewed experimental workcopy")
        receipt = json.loads((root / "work" / run["destination"] / "application.json").read_bytes())
        uid, = (o["id"] for o in receipt["outcomes"] if o["operation"] == "OP-" + layer)
        source = ["--workcopy", run["destination"]]
        inputs = ["--realizes", uid]
    if hashes(root / "model") != before:
        raise RuntimeError("Seed changed")
    return invoke("explore", *source, "--strict", "--output", "reports/recall")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    print(json.dumps(exercise(parser.parse_args().destination), indent=2))
