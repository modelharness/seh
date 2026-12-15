"""Reporting integrity and atomicity using a native, manifest-checked fixture."""
import importlib.util
import json
import os
from pathlib import Path
import shutil

import pytest

pytest.importorskip('jinja2',reason='Install the optional reporting dependency set')

from seh import evidence
from seh.inspection import InspectionError, hashes
from seh.reporting import service, render
from seh.reporting.data import plain

REPO=Path(__file__).resolve().parents[2]


@pytest.fixture(scope='module')
def demo(tmp_path_factory):
    spec=importlib.util.spec_from_file_location('reporting_demo',REPO/'scripts/prepare_reporting_demo.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.prepare(tmp_path_factory.mktemp('reporting')/'demo')


@pytest.fixture
def project(demo,tmp_path):
    root=tmp_path/'project';shutil.copytree(demo,root)
    profile=json.loads((root/'config/reporting.json').read_text())
    profile['figures']=False;profile['formats']=['md','json']
    save_profile(root,profile)
    return root


def save_profile(root,profile):
    (root/'config/reporting.json').write_text(json.dumps(profile),encoding='utf-8')


def generate(root,name='one',**kw):
    return service.generate(root,Path('config/reporting.json'),root/'reports'/name,**kw)


def read(root,name='one',file='report-data.json'):
    return json.loads((root/'reports'/name/file).read_text(encoding='utf-8'))


def test_content_chains_reproducibility_and_preservation(project):
    before={folder:hashes(project/folder) for folder in ('model','work','config','needs')}
    generate(project);generate(project,'two')
    one=project/'reports/one';two=project/'reports/two'
    for name in ('report-data.json','SSS.json','SSDD.json','SSS.md','SSDD.md','traceability.csv'):
        assert (one/name).read_bytes()==(two/name).read_bytes()
    data=read(project)
    chain=data['traces'][0]
    assert all(chain[k] for k in ('oa_id','sa_id','la_id','pa_id','la_owner_id','pa_owner_id'))
    assert len(chain['realization_ids'])==3
    native={r['id']:r for r in data['relations']}
    for relation,source,target in zip(chain['realization_ids'],('sa_id','la_id','pa_id'),('oa_id','sa_id','la_id')):
        assert native[relation]['source_id']==chain[source]
        assert native[relation]['target_id']==chain[target]
    for owner,function in (('la_owner_id','la_id'),('pa_owner_id','pa_id')):
        assert any(r['type']=='ComponentFunctionalAllocation' and r['source_id']==chain[owner] and r['target_id']==chain[function] for r in native.values())
    assert data['engineering_approval']=='pending'
    assert data['behavioral_verification']==data['native_capella_validation']=='not_run'
    assert all(link['status']=='draft' for link in data['records']['links'])
    sss=read(project,file='SSS.json')
    system=next(s for s in sss['sections'] if s['id']=='sss-requirements')
    appendix=next(s for s in sss['sections'] if s['id']=='sss-process')
    assert 'REQ-DEMO' in json.dumps(system) and 'REQ-MODEL' not in json.dumps(system)
    assert 'Construct the candidate architecture model.' in json.dumps(appendix)
    assert 'The proposed system shall retain the original observation.' in json.dumps(system)
    assert 'Not run' in json.dumps(sss)
    assert 'figures/context.png' not in (one/'SSS.md').read_text()
    manifest=read(project,file='manifest.json')
    assert manifest['artifact_hashes']=={k:v for k,v in hashes(one).items() if k!='manifest.json'}
    assert manifest['formats']==['md','json']
    assert manifest['visual_review']=='not_run'
    assert {folder:hashes(project/folder) for folder in before}==before


@pytest.mark.parametrize('mutation,match',[
    ('anchor','anchor'),('root','architecture'),('classification','classification'),('evidence','dangling'),('narrative','reference')])
def test_invalid_ids_and_references_publish_nothing(project,mutation,match):
    profile=json.loads((project/'config/reporting.json').read_text())
    if mutation=='anchor':profile['requirements']['REQ-DEMO']['sa_anchor_id']=profile['roots']['LA']
    elif mutation=='root':profile['roots']['OA']=profile['roots']['SA']
    elif mutation=='classification':del profile['requirements']['REQ-MODEL']
    elif mutation=='narrative':profile['narratives']['scope']['model_ids']=['missing']
    else:
        records=json.loads((project/'needs/records.json').read_text());records['links'][0]['model_id']='missing'
        (project/'needs/records.json').write_text(json.dumps(records))
    save_profile(project,profile)
    with pytest.raises(InspectionError,match=match):generate(project)
    assert not (project/'reports/one').exists()
    diagnostics=list((project/'reports/report-failures').glob('*.json'))
    assert json.loads(diagnostics[0].read_text())['status']=='failed_not_published'


def test_model_checks_never_become_behavioral_verification(project):
    context=evidence.model_context(project,'demo')
    artifact=dict(kind='model_check',model_digest=context['base_digest'],status='passed')
    (project/'check.json').write_text(json.dumps(artifact))
    profile=json.loads((project/'config/reporting.json').read_text())
    profile['verification_evidence']=[dict(path='check.json',kind='model_check',requirement_ids=['REQ-DEMO'])]
    save_profile(project,profile);generate(project)
    assert 'Not run' in json.dumps(read(project,file='SSS.json'))
    assert read(project)['behavioral_verification']=='not_run'
    assert read(project)['native_capella_validation']=='not_run'
    artifact['model_digest']='0'*64;(project/'check.json').write_text(json.dumps(artifact))
    with pytest.raises(InspectionError,match='Stale'):generate(project,'stale')
    assert not (project/'reports/stale').exists()


def test_inconsistent_verification_scope_and_missing_source(project):
    context=evidence.model_context(project,'demo')
    (project/'result.json').write_text(json.dumps(dict(kind='scenario_result',model_digest=context['base_digest'],status='passed',requirement_ids=['REQ-MODEL'])))
    profile=json.loads((project/'config/reporting.json').read_text())
    profile['verification_evidence']=[dict(path='result.json',kind='scenario_result',requirement_ids=['REQ-DEMO'])]
    save_profile(project,profile)
    with pytest.raises(InspectionError,match='references disagree'):generate(project)
    profile['verification_evidence']=[];save_profile(project,profile)
    (project/'README.md').unlink()
    with pytest.raises(InspectionError,match='Missing local document'):generate(project,'missing-source')


def test_changing_sources_prevents_publication(project,monkeypatch):
    original=render.markdown
    def changing(*args):
        (project/'README.md').write_text('changed during rendering')
        return original(*args)
    monkeypatch.setattr(render,'markdown',changing)
    with pytest.raises(InspectionError,match='input changed'):generate(project)
    assert not (project/'reports/one').exists()
    assert not list((project/'reports').glob('.seh-report-*'))


def test_broken_native_reference_gate(project,monkeypatch):
    original=evidence.model_context
    def broken(*args):
        context=original(*args);context['unresolved_references']=[dict(source='synthetic',reference='#missing')]
        return context
    monkeypatch.setattr(evidence,'model_context',broken)
    with pytest.raises(InspectionError,match='Broken native'):generate(project)
    assert not (project/'reports/one').exists()


def test_missing_renderer_and_format_override(project):
    profile=json.loads((project/'config/reporting.json').read_text())
    profile['formats']=['pdf'];profile['renderers']={'soffice':'nonexistent-seh-soffice'}
    save_profile(project,profile)
    with pytest.raises(InspectionError,match='Missing renderer'):generate(project)
    generate(project,'override',formats=['md'])
    assert read(project,'override','manifest.json')['formats']==['md']
    assert (project/'reports/override/SSS.md').exists()
    assert not (project/'reports/override/SSS.pdf').exists()
    with pytest.raises(InspectionError,match='Formats'):generate(project,'invalid',formats=['html'])


def test_conversion_failure_is_atomic(project,monkeypatch):
    monkeypatch.setattr(render,'preflight',lambda *args:({},{}))
    monkeypatch.setattr(render,'word',lambda *args:None)
    def fail(*args):raise InspectionError('simulated conversion failure')
    monkeypatch.setattr(render,'pdf_and_pages',fail)
    with pytest.raises(InspectionError,match='conversion failure'):generate(project,formats=['pdf'])
    assert not (project/'reports/one').exists()
    assert not list((project/'reports').glob('.seh-report-*'))


def test_existing_destination_and_path_escape(project):
    generate(project);before=hashes(project/'reports/one')
    with pytest.raises(InspectionError,match='already exists'):generate(project)
    assert hashes(project/'reports/one')==before
    with pytest.raises(InspectionError,match='below reports'):service.generate(project,Path('config/reporting.json'),project/'outside')


def test_description_sanitizer():
    assert plain('<p>Hello &amp; <b>world</b></p><script>bad()</script><style>bad</style><p>Next</p>')=='Hello & world Next'


def test_requirement_types_and_legacy_profile(project):
    records=json.loads((project/'needs/records.json').read_text())
    original=records['requirements'][0]
    second=dict(original,id='REQ-SECOND',statement='The proposed system shall retain a data item.')
    records['requirements'].append(second)
    anchor=next(link['model_id'] for link in records['links'] if link['id']=='LINK-ANCHOR')
    records['links'].append(dict(id='LINK-SECOND',status='draft',record_id='REQ-SECOND',model_id=anchor,relation='candidate_target',rationale='Explicit candidate anchor for grouping test.'))
    (project/'needs/records.json').write_text(json.dumps(records))
    profile=json.loads((project/'config/reporting.json').read_text())
    profile['requirements']['REQ-DEMO']['report_type']='functional'
    profile['requirements']['REQ-SECOND']=dict(profile['requirements']['REQ-DEMO'],report_type='data')
    save_profile(project,profile);generate(project)
    section=next(s for s in read(project,file='SSS.json')['sections'] if s['id']=='sss-requirements')
    groups={};current=None
    for block in section['blocks']:
        if block['kind']=='subheading':current=block['text'];groups[current]=[]
        elif current:groups[current].append(block)
    assert 'REQ-DEMO' in json.dumps(groups['3.1 Functional requirements'])
    assert 'REQ-SECOND' in json.dumps(groups['3.2 Data requirements'])
    assert 'REQ-DEMO' not in json.dumps(groups['3.2 Data requirements'])
    assert 'No separately classified' in json.dumps(groups['3.4 Nonfunctional requirements'])
    assert 'REQ-MODEL' not in json.dumps(section)
    assert original['statement'] in json.dumps(section)
    assert '#### REQ-DEMO' in (project/'reports/one/SSS.md').read_text()
    del profile['requirements']['REQ-DEMO']['report_type'];save_profile(project,profile);generate(project,'legacy')
    section=next(s for s in read(project,'legacy','SSS.json')['sections'] if s['id']=='sss-requirements')
    assert '3.6 Requirements awaiting type classification' in json.dumps(section)
    profile['requirements']['REQ-DEMO']['report_type']='invented';save_profile(project,profile)
    with pytest.raises(InspectionError,match='Invalid reporting profile'):generate(project,'bad-type')


def test_capella_view_semantics_and_allocation_tables(project):
    generate(project)
    data=read(project);figures=read(project,file='figures.json');doc=read(project,file='SSDD.json')
    relations={r['id']:r for r in data['relations']}
    for layer in ('OA','SA','LA','PA'):
        section=next(s for s in doc['sections'] if s['id']=='ssdd-'+layer)
        table=next(b for b in section['blocks'] if b['kind']=='table' and b['headers'][-1]=='Native allocation UUID')
        expected={r['id'] for r in relations.values() if r['type']=='ComponentFunctionalAllocation' and r['layer']==layer}
        assert {row[-1] for row in table['rows']}==expected
        architecture=figures['layer-'+layer]
        components=set(architecture['component_ids'])
        assert components=={uid for uid in data['visible_ids'] if data['nodes'][uid]['category']=='component' and data['nodes'][uid]['layer']==layer}
        assert architecture['native_component_exchange_ids']==[]
        for source,target in architecture['containment_pairs']:
            assert data['nodes'][target]['parent_id']==source
        flowkeys=['flow-'+layer]+figures['flow-'+layer].get('continuations',[])
        actual=[uid for key in flowkeys for uid in figures[key]['exchange_ids']]
        assert len(actual)==len(set(actual))
        assert set(actual)=={r['id'] for r in relations.values() if r['type']=='FunctionalExchange' and r['layer']==layer}
        for key in flowkeys:
            item=figures[key]
            assert item['native_functional_chain_ids']==[]
            for uid in item['exchange_ids']:
                relation=relations[uid]
                assert {relation['source_owner_id'],relation['target_owner_id']}<=set(item['function_ids'])
                if layer!='OA':assert {relation['source_id'],relation['target_id']}<=set(item['port_ids'])
    for path in (project/'reports/one/figures').glob('*.dot'):
        assert 'allocates' not in path.read_text() and 'realizes' not in path.read_text()
    assert not any(b.get('figure_id')=='traceability' for s in doc['sections'] for b in s['blocks'])


@pytest.mark.skipif(not os.environ.get('SEH_REPORT_TOOLS'),reason='Set SEH_REPORT_TOOLS to run real office rendering')
def test_real_office_formats_have_shared_content(project):
    from docx import Document
    from pypdf import PdfReader
    profile=json.loads((project/'config/reporting.json').read_text())
    profile['renderers']=json.loads(Path(os.environ['SEH_REPORT_TOOLS']).read_text(encoding='utf-8-sig'))
    profile['figures']=True;save_profile(project,profile)
    generate(project,formats=['md','json','docx','pdf'])
    for name in ('SSS','SSDD'):
        doc=read(project,file=name+'.json')
        pdf=' '.join(page.extract_text() for page in PdfReader(project/'reports/one'/f'{name}.pdf').pages)
        word=Document(project/'reports/one'/f'{name}.docx')
        wordtext=' '.join(p.text for p in word.paragraphs)+' '+' '.join(c.text for t in word.tables for r in t.rows for c in r.cells)
        for text in ('REQ-DEMO','DEMO '+name+' 001','Draft','not_run'):
            assert text in pdf and text in wordtext
        for text in ('model_digest','evidence_digest','profile_digest'):
            assert doc[text] in pdf and doc[text] in wordtext
        assert word.element.xpath('//w:tblHeader')
        assert word.element.xpath('//w:bookmarkStart')
        assert word.element.xpath('//w:hyperlink')
        assert read(project,file='checks.json')['documents'][name]['visual_review']=='not_run'
