#!/usr/bin/env python3
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

docx_path = r"e:\aispider\蔚领公共事务部常用政府网站.docx"

try:
    # Open the .docx as a zip file
    with zipfile.ZipFile(docx_path, 'r') as zip_ref:
        # Read the main document XML
        document_xml = zip_ref.read('word/document.xml').decode('utf-8')
        
        # Read the relationships file to get hyperlink URLs
        rels_xml = zip_ref.read('word/_rels/document.xml.rels').decode('utf-8')
        
    print("=" * 80)
    print("HYPERLINKS (from document.xml.rels)")
    print("=" * 80)
    
    # Parse relationships to build a map of relationship IDs to URLs
    rels_root = ET.fromstring(rels_xml)
    hyperlinks = {}
    
    # Namespace for relationships
    ns = {'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
    
    for rel in rels_root.findall('.//r:Relationship', ns):
        rel_id = rel.get('Id')
        rel_type = rel.get('Type')
        target = rel.get('Target')
        
        # Filter for hyperlinks
        if 'hyperlink' in rel_type.lower():
            hyperlinks[rel_id] = target
            print(f"ID: {rel_id} -> URL: {target}")
    
    if not hyperlinks:
        print("No hyperlinks found in relationships")
    
    print("\n" + "=" * 80)
    print("TEXT CONTENT (from document.xml)")
    print("=" * 80)
    
    # Parse the main document
    doc_root = ET.fromstring(document_xml)
    
    # Define namespace for Word documents
    namespaces = {
        'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
        'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    }
    
    # Extract all paragraphs
    paragraphs = doc_root.findall('.//w:p', namespaces)
    
    para_count = 0
    for i, para in enumerate(paragraphs, 1):
        # Get text from all text elements in the paragraph
        text_elements = para.findall('.//w:t', namespaces)
        para_text = ''.join([t.text for t in text_elements if t.text])
        
        # Get hyperlink information
        hyperlink_elements = para.findall('.//w:hyperlink', namespaces)
        
        # Print paragraph text if not empty
        if para_text.strip():
            para_count += 1
            print(f"\n[Paragraph {para_count}]")
            print(f"Text: {para_text}")
        
        # Print hyperlinks in this paragraph
        for hl in hyperlink_elements:
            hl_id = hl.get('{' + namespaces['r'] + '}id')
            if hl_id and hl_id in hyperlinks:
                hl_text = ''.join([t.text for t in hl.findall('.//w:t', namespaces) if t.text])
                hl_url = hyperlinks[hl_id]
                print(f"  └─ Hyperlink: [{hl_text}] -> {hl_url}")
    
    print("\n" + "=" * 80)
    print(f"SUMMARY: Found {len(hyperlinks)} hyperlinks and {para_count} non-empty paragraphs")
    print("=" * 80)

except FileNotFoundError:
    print(f"Error: File not found at {docx_path}")
except Exception as e:
    print(f"Error: {type(e).__name__}: {e}")
    import traceback
    traceback.print_exc()
