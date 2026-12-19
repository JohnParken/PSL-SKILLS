"""Repository-only acceptance of independently built runtime packages."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime_package_wps_cases
import runtime_package_spreadsheet_cases
import runtime_package_general_cases


class SkillRuntimePackages(runtime_package_wps_cases.RuntimePackageWpsCases,
                           runtime_package_spreadsheet_cases.RuntimePackageSpreadsheetCases,
                           runtime_package_general_cases.RuntimePackageGeneralCases):
    """Accept separate read-only runtime packages using synthetic task fixtures."""


if __name__ == "__main__":
    import unittest
    unittest.main(verbosity=2)
