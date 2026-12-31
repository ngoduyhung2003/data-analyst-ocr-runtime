"""Bounded offline extraction of an explicit website field; not an authority verifier."""
import re, subprocess, hashlib

def website_field(text, expected_domain):
    # Only accept a complete labelled field, not an arbitrary URL/email occurrence.
    labels = re.findall(r'(?im)\bWebsite\s*:\s*([^\s]+)', text)
    if len(labels) != 1:
        raise ValueError('CERTIFICATE_WEBSITE_MISSING_OR_AMBIGUOUS')
    raw = labels[0].lower()
    if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}', raw):
        raise ValueError('CERTIFICATE_WEBSITE_INVALID')
    domain = raw.removeprefix('www.')
    if domain != expected_domain.lower():
        raise ValueError('CERTIFICATE_WEBSITE_MISMATCH')
    return {'field':'website','page':1,'value':raw,'normalized_domain':domain,'status':'MATCH_SCOPED'}

def extract_website(pdf, expected_sha, expected_domain):
    data = pdf.read_bytes()
    if len(data)>5_000_000 or hashlib.sha256(data).hexdigest()!=expected_sha:
        raise ValueError('CERTIFICATE_HASH_OR_SIZE_MISMATCH')
    p = subprocess.run(['pdftotext','-f','1','-l','1','-layout','-','-'],input=data,capture_output=True,timeout=10,check=True)
    if len(p.stdout)>200_000: raise ValueError('CERTIFICATE_TEXT_LIMIT')
    result=website_field(p.stdout.decode('utf-8','strict'),expected_domain)
    result['source_sha256']=expected_sha
    return result
