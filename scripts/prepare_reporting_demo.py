"""Prepare a manifest-checked synthetic project using SEH's audited workflow.

No research work/ directories or hand-written native XML are used by this demo.
"""
import argparse
import json
from pathlib import Path
import shutil

import capellambse
from seh import evidence, workflow
from seh.inspection import InspectionError, hashes
from seh.lifecycle import library_warnings

REPO = Path(__file__).resolve().parents[1]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True)+'\n', encoding='utf-8')


def seed_project(destination):
    seed=REPO/'tests/fixtures/reporting-seed'
    manifest=json.loads((seed/'manifest.json').read_text())
    if hashes(seed/'project')!=manifest['files']:
        raise InspectionError('Reporting seed manifest mismatch')
    destination=Path(destination).resolve()
    destination.mkdir(parents=True,exist_ok=False)
    shutil.copytree(seed/'project',destination/'model/seed')
    write(destination/'config/model-manifest.json',dict(files=[dict(path='model/seed/'+k,sha256=v) for k,v in manifest['files'].items()]))
    (destination/'config/model.toml').write_text('[reference_model]\nname="Synthetic reporting fixture"\ncapella_version="7.1.0"\nentrypoint="model/seed/Research Data Quality.aird"\nmanifest="config/model-manifest.json"\n[workspace]\nwork_directory="work"\nreports_directory="reports"\n',encoding='utf-8')
    (destination/'README.md').write_text('Synthetic reporting demo. Proposed recording behavior; no approved engineering requirements or behavioral verification.\n',encoding='utf-8')
    return destination, manifest


def prepare(destination, renderers=None):
    destination, manifest = seed_project(destination)
    with library_warnings():
        model=capellambse.MelodyModel(destination/'model/seed/Research Data Quality.aird')
        roots={layer:getattr(model,layer.lower()).uuid for layer in ('OA','SA','LA','PA')}
        roots['system']=model.sa.parent.uuid
        parents={layer:(model.oa.activity_pkg.activities[0] if layer=='OA' else getattr(model,layer.lower()).root_function).uuid for layer in ('OA','SA','LA','PA')}
        components={layer:getattr(model,layer.lower()).root_component.uuid for layer in ('LA','PA')}
    records=dict(schema_version=1,sources=[dict(id='SRC-DEMO',status='draft',kind='document',locator='README.md',excerpt='Synthetic proposed recording behavior.')],assumptions=[],needs=[dict(id='NEED-DEMO',status='draft',statement='Retain reported observations for review.',source_ids=['SRC-DEMO'],assumption_ids=[])],requirements=[dict(id='REQ-DEMO',status='draft',statement='The proposed system shall retain the original observation.',source_ids=['SRC-DEMO'],assumption_ids=[],need_ids=['NEED-DEMO'],acceptance_criteria=['The original observation remains readable in a proposed test.']),dict(id='REQ-MODEL',status='draft',statement='Construct the candidate architecture model.',source_ids=['SRC-DEMO'],assumption_ids=[],need_ids=['NEED-DEMO'],acceptance_criteria=['Review native links.'])],decisions=[],links=[])
    affected=list(parents.values())+list(components.values())
    for i,uid in enumerate(affected):
        records['links'].append(dict(id=f'LINK-PLACE-{i}',status='draft',record_id='REQ-DEMO',model_id=uid,relation='placement',rationale='Synthetic placement for reporting checks.'))
    operations=[dict(id='OP-'+layer,action='add_function',parent_id=parents[layer],name='Retain observation '+layer,description='<p>Synthetic candidate responsibility.</p>') for layer in ('OA','SA','LA','PA')]
    operations += [dict(id='OP-OUT'+layer,action='add_function',parent_id=parents[layer],name='Review observation '+layer,description='Synthetic exchange target, not verified behavior.') for layer in ('OA','SA','LA','PA')]
    operations += [dict(id='OP-C'+layer,action='add_component',parent_id=components[layer],name='Candidate recorder '+layer,description='Synthetic processing responsibility.',**({'nature':'BEHAVIOR'} if layer=='PA' else {})) for layer in ('LA','PA')]
    operations += [dict(id='OP-A'+layer,action='allocate_function',component_id='@OP-C'+layer,function_id='@OP-'+layer) for layer in ('LA','PA')]
    operations += [dict(id='OP-AOUT'+layer,action='allocate_function',component_id='@OP-C'+layer,function_id='@OP-OUT'+layer) for layer in ('LA','PA')]
    operations += [dict(id='OP-E'+layer,action='add_exchange',parent_id=parents[layer],source_function_id='@OP-'+layer,target_function_id='@OP-OUT'+layer,name='Reported observation '+layer,description='Synthetic native functional exchange.') for layer in ('OA','SA','LA','PA')]
    operations += [dict(id='OP-R'+a+b,action='add_realization',realizing_id='@OP-'+a,realized_id='@OP-'+b) for a,b in (('SA','OA'),('LA','SA'),('PA','LA'))]
    operations += [dict(id='OP-RCOMP',action='add_realization',realizing_id='@OP-CPA',realized_id='@OP-CLA')]
    context=evidence.model_context(destination)
    proposal=dict(schema_version=1,id='PROP-REPORT-DEMO',status='draft',base_digest=context['base_digest'],evidence_digest=evidence.digest(records),requirement_ids=['REQ-DEMO'],affected_ids=affected,operations=operations,rationale='Manifest-matching synthetic reporting demonstration.',expected_checks=['Preservation and native relation reload; no behavioral verification.'],review_required=True)
    write(destination/'needs/before.json',records)
    write(destination/'proposals/demo.json',proposal)
    result=workflow.run(destination,'report-demo','Create an isolated synthetic reporting fixture through supported SEH operations.',records,proposal,'demo',allow_draft=True)
    if not result['passed']:
        raise InspectionError('Demo workflow failed: '+json.dumps(result))
    receipt=json.loads((destination/'work/demo/application.json').read_text())
    ids={x['operation']:x['id'] for x in receipt['outcomes'] if 'id' in x}
    records['links'].append(dict(id='LINK-ANCHOR',status='draft',record_id='REQ-DEMO',model_id=ids['OP-SA'],relation='candidate_target',rationale='Explicit reporting SA anchor, not satisfaction.'))
    write(destination/'needs/records.json',records)
    profile=dict(schema_version=1,project='Synthetic Reporting Demo',revision='Draft 1',workcopy='demo',records='needs/records.json',documents={'SSS':'DEMO SSS 001','SSDD':'DEMO SSDD 001'},roots=roots,formats=['md','json','docx','pdf'],figures=True,requirements={'REQ-DEMO':dict(classification='system',category='Functional recording',verification_method=None,sa_anchor_id=ids['OP-SA']),'REQ-MODEL':dict(classification='modeling_obligation',category='Model construction',verification_method=None)},narratives={'scope':dict(text='A synthetic recording system used only to exercise the reporting pipeline.',source_ids=['SRC-DEMO'],model_ids=[roots['system']])},gaps=['Interface format, performance thresholds and hardware decisions remain unresolved.'],renderers=renderers or {},verification_evidence=[])
    write(destination/'config/reporting.json',profile)
    write(destination/'config/fixture-check.json',dict(seed_manifest_matches=True,seed_files=manifest['files'],workflow_status=result['status'],human_review='pending',native_validation='not_run'))
    return destination


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',type=Path)
    parser.add_argument('--tools',type=Path)
    args=parser.parse_args()
    print(prepare(args.destination,json.loads(args.tools.read_text(encoding='utf-8-sig')) if args.tools else None))
