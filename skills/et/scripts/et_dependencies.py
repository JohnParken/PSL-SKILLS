"""Check ET's required calculation dependency and optional XML acceleration."""
import re


def dependency_status():
    """Require a working pandas 2.x-or-later data-frame implementation."""
    import pandas as pd
    version = pd.__version__
    match = re.match(r'^([0-9]+)\.([0-9]+)\.([0-9]+)', version)
    if match is None or tuple(map(int, match.groups())) < (2, 0, 0):
        raise RuntimeError('pandas >=2.0.0 required; installed ' + version)
    if pd.DataFrame({'id': ['001']}, dtype=object).iat[0, 0] != '001':
        raise RuntimeError('pandas object frame verification failed')
    from wps_ooxml_lxml import optional_etree

    etree = optional_etree()
    xml = etree.LXML_VERSION if etree is not None else None
    return version, '.'.join(map(str, xml[:3])) if xml else None
