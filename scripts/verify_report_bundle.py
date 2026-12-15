"""Verify artifact hashes and shared text without changing a generated bundle."""
import argparse
import json
from pathlib import Path
import re

from seh.inspection import hashes, InspectionError


def verify(bundle):
    bundle=Path(bundle).resolve()
    manifest=json.loads((bundle/'manifest.json').read_text(encoding='utf-8'))
    actual={k:v for k,v in hashes(bundle).items() if k!='manifest.json'}
    if actual!=manifest['artifact_hashes']:
        raise InspectionError('Bundle artifact hashes do not match the manifest')
    normalize=lambda text:re.sub(r'\s+','',text)
    results={}
    for name in ('SSS','SSDD'):
        document=json.loads((bundle/(name+'.json')).read_text(encoding='utf-8'))
        for field in ('model_digest','evidence_digest','profile_digest'):
            if document[field]!=manifest[field]:
                raise InspectionError('Document revision mismatch: '+name+' '+field)
        expected=[b['text'] for b in document['front']]
        for section in document['sections']:
            expected.append(section['title'])
            for block in section['blocks']:
                if block['kind'] in ('paragraph','subheading','requirement_heading'):expected.append(block['text'])
                elif block['kind']=='figure':
                    figures=json.loads((bundle/'figures.json').read_text(encoding='utf-8'))
                    if figures[block['figure_id']]['status']!='disabled_by_profile':expected.append(block['caption'])
                elif block['kind']=='table':
                    expected.extend(block['headers']);expected.extend(cell for row in block['rows'] for cell in row)
        texts={}
        if (bundle/(name+'.docx')).exists():
            from docx import Document
            word=Document(bundle/(name+'.docx'))
            texts['docx']=''.join(p.text for p in word.paragraphs)+''.join(c.text for t in word.tables for row in t.rows for c in row.cells)
        pages=None
        if (bundle/(name+'.pdf')).exists():
            from pypdf import PdfReader
            pdf=PdfReader(bundle/(name+'.pdf'));pages=len(pdf.pages)
            texts['pdf']=''.join(page.extract_text() or '' for page in pdf.pages)
        for fmt,text in texts.items():
            normalized=normalize(text)
            missing=[x for x in expected if normalize(x) not in normalized]
            if missing:
                raise InspectionError('Missing shared text in '+name+' '+fmt+': '+repr(missing[:3]))
        results[name]=dict(expected_text_blocks=len(expected),checked_formats=list(texts),pages=pages,content_equivalent=True if texts else None)
    return dict(status='passed',scope='Artifact hashes, revision digests and all shared text blocks; no behavioral or native Capella validation',model_digest=manifest['model_digest'],documents=results,visual_review='pending_explicit_review')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle',type=Path)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    result=verify(args.bundle)
    text=json.dumps(result,indent=2)+'\n'
    if args.output:
        if args.output.resolve().is_relative_to(args.bundle.resolve()):
            raise InspectionError('Check output must be outside the immutable bundle')
        args.output.parent.mkdir(parents=True,exist_ok=True)
        with args.output.open('x',encoding='utf-8') as stream:stream.write(text)
    print(text)
