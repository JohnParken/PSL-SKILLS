"""Check ET's calculation runtime and optional XML acceleration."""
import sys


def dependency_status():
    """Verify the typed frame and report optional XML acceleration."""
    if sys.version_info < (3, 10):
        raise RuntimeError('Python >=3.10 required for ET runtime dependencies')
    from tabular_compute_query import ObjectFrame
    from wps_ooxml_lxml import optional_etree

    frame = ObjectFrame(('id',), (2,), [{'id': '001'}])
    if frame.size != 1 or frame.to_dict('records') != [{'id': '001'}]:
        raise RuntimeError('Object frame verification failed')
    etree = optional_etree()
    xml = etree.LXML_VERSION if etree is not None else None
    return '.'.join(map(str, xml[:3])) if xml else None
