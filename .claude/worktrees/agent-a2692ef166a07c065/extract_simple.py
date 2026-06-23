#!/usr/bin/env python3
import sys
import zipfile
import xml.etree.ElementTree as ET

docx_path = r"e:\aispider\蔚领公共事务部常用政府网站.docx"

try:
    # Open the .docx as a zip file
    with zipfile.ZipFile(docx_path, 'r') as zf:
        print("Files in archive:")
        for name in zf.namelist():
            print(f"  {name}")
        
        # Try to extract and parse the document
        doc_data = zf.read('word/document.xml')
        rels_data = zf.read('word/_rels/document.xml.rels')
        
except Exception as e:
    print(f"ERROR: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

try:
    # Parse relationships
    rels_root = ET.fromstring(rels_data)
    ns_r = {'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
    
    hyperlinks = {}
    for rel in rels_root.findall('.//r:Relationship', ns_r):
        rel_id = rel.get('Id')
        target = rel.get('Target')
        rel_type = rel.get('Type', '')
        if 'hyperlink' in rel_type.lower():
            hyperlinks[rel_id] = target
    
    print("\n" + "="*80)
    print(f"FOUND {len(hyperlinks)} HYPERLINKS:")
    print("="*80)
    for rid, url in sorted(hyperlinks.items()):
        print(f"{rid}: {url}")
        
except Exception as e:
    print(f"ERROR parsing rels: {e}")
    import traceback
    traceback.print_exc()

try:
    # Parse document
    doc_root = ET.fromstring(doc_data)
    ns_w = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    ns_r_doc = {'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
    
    paragraphs = doc_root.findall('.//w:p', ns_w)
    
    print("\n" + "="*80)
    print(f"FOUND {len(paragraphs)} PARAGRAPHS:")
    print("="*80)
    
    para_num = 0
    for para in paragraphs:
        # Extract all text in paragraph
        texts = []
        for t in para.findall('.//w:t', ns_w):
            if t.text:
                texts.append(t.text)
        
        if texts:
            para_num += 1
            full_text = ''.join(texts)
            print(f"\n[{para_num}] {full_text}")
            
            # Check for hyperlinks
            for hl in para.findall('.//w:hyperlink', ns_w):
                hl_id = hl.get('{' + ns_r_doc['r'] + '}id')
                hl_texts = []
                for t in hl.findall('.//w:t', ns_w):
                    if t.text:
                        hl_texts.append(t.text)
                if hl_id and hl_id in hyperlinks:
                    hl_text = ''.join(hl_texts)
                    hl_url = hyperlinks[hl_id]
                    print(f"    → LINK: [{hl_text}] = {hl_url}")
    
    print("\n" + "="*80)
    print(f"SUMMARY: {len(hyperlinks)} hyperlinks, {para_num} non-empty paragraphs")
    
except Exception as e:
    print(f"ERROR parsing document: {e}")
    import traceback
    traceback.print_exc()
