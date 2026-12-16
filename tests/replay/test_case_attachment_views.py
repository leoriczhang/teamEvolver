"""Media sniffing only promotes known binary formats, not active content."""

import hashlib

import pytest

from team_replay.datasets.case_views import material_content_type, verified_material_bytes


@pytest.mark.parametrize(('input_type', 'data', 'content_type'), [
    ('image', b'\xff\xd8\xfftest', 'image/jpeg'),
    ('video', b'\x00\x00\x00\x20ftypisom', 'video/mp4'),
    ('image', b'<svg onload="blocked">', 'application/octet-stream'),
])
def test_extensionless_material_uses_native_type_and_known_signature(input_type, data, content_type):
    assert material_content_type({'path': 'upload', 'input_type': input_type}, data) == content_type


def test_attachment_content_must_match_the_pinned_bytes():
    valid = b'first attachment'
    record = {'size': len(valid), 'sha256': hashlib.sha256(valid).hexdigest()}
    assert verified_material_bytes(record, valid) == valid
    with pytest.raises(ValueError, match='hash or size mismatch'):
        verified_material_bytes(record, b'other attachment')
