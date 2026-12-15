from pathlib import Path
import shutil

import capellambse
import pytest

from seh import changes
from seh.inspection import InspectionError, hashes

SEED = Path(__file__).resolve().parents[1] / "fixtures/platform-seed/project"


def test_hardware_links_and_deployment_preserve_identity(tmp_path):
    project = tmp_path / "project"
    source = hashes(SEED)
    shutil.copytree(SEED, project)
    entry = project / "Platform.aird"
    model = capellambse.MelodyModel(entry)
    parent = model.pa.root_component
    assembly = parent.owned_components.create("PhysicalComponent", name="Assembly", nature="NODE")
    behavior = parent.owned_components.create("PhysicalComponent", name="Scheduling", nature="BEHAVIOR")
    host_part, = assembly.representing_parts
    behavior_part, = behavior.representing_parts
    deployment = host_part.deployment_links.create("PartDeploymentLink", location=host_part,
                                                  deployed_element=behavior_part)

    def node(key, name):
        return dict(id=key, action="add_component", parent_id=assembly.uuid,
                    name=name, description="Hardware", nature="NODE")

    move = dict(id="OP-MOVE", action="move_deployment", deployment_id=deployment.uuid,
                old_host_id=assembly.uuid, host_id="@OP-DSP")
    link = dict(id="OP-LINK", action="add_physical_link", parent_id=assembly.uuid,
                first_id="@OP-DSP", second_id="@OP-MIC", name="Capture", description="PCM")
    proposal = dict(id="TEST-HARDWARE", base_digest="0" * 64,
                    operations=[node("OP-DSP", "DSP"), node("OP-MIC", "Microphone"), move, link])
    outcomes = changes.execute_operations(model, proposal)
    assert outcomes[2]["id"] == deployment.uuid
    model.save()
    reloaded = capellambse.MelodyModel(entry)
    changes.verify_outcomes(reloaded, outcomes)
    assert reloaded.by_uuid(deployment.uuid).deployed_element.type.uuid == behavior.uuid
    assert not reloaded.by_uuid(host_part.uuid).deployment_links
    assert hashes(SEED) == source

    with pytest.raises(InspectionError, match="Unexpected existing"):
        changes.execute_operations(reloaded, dict(proposal, operations=[
            dict(move, host_id=outcomes[1]["id"])]))
    with pytest.raises(InspectionError, match="distinct node children"):
        changes.execute_operations(reloaded, dict(proposal, operations=[
            dict(link, first_id=outcomes[0]["id"], second_id=outcomes[0]["id"])]))
