import unittest

import pandas as pd

from dashboard.geography import UNKNOWN_REGION, add_country_fields, region_options


class DashboardGeographyTests(unittest.TestCase):
    def test_country_names_regions_and_youtube_unknown_code(self):
        frame = pd.DataFrame(
            {"country_code": ["UZ", "ZZ", "US", "BR", "DE", None, ""]}
        )

        result = add_country_fields(frame)

        uzbekistan = result[result["country_code"] == "UZ"].iloc[0]
        unknown = result[result["country_code"] == "ZZ"]
        self.assertEqual(uzbekistan["country_name"], "Uzbekistan")
        self.assertEqual(uzbekistan["region"], "Asia")
        self.assertEqual(uzbekistan["country_iso3"], "UZB")
        self.assertTrue((unknown["country_name"] == UNKNOWN_REGION).all())
        self.assertTrue((unknown["region"] == UNKNOWN_REGION).all())
        self.assertTrue((unknown["country_iso3"] == "").all())
        self.assertEqual(
            result.loc[result["country_code"] == "US", "country_iso3"].iloc[0],
            "USA",
        )
        self.assertEqual(
            result.loc[result["country_code"] == "DE", "country_iso3"].iloc[0],
            "DEU",
        )
        self.assertEqual(
            result.loc[result["country_code"] == "US", "region"].iloc[0], "Americas"
        )
        self.assertEqual(
            result.loc[result["country_code"] == "BR", "region"].iloc[0], "Americas"
        )
        self.assertEqual(
            result.loc[result["country_code"] == "DE", "region"].iloc[0], "Europe"
        )

    def test_region_options_follow_display_order(self):
        frame = add_country_fields(
            pd.DataFrame({"country_code": ["ZZ", "DE", "US", "UZ"]})
        )
        self.assertEqual(
            region_options(frame), ["Americas", "Europe", "Asia", UNKNOWN_REGION]
        )


if __name__ == "__main__":
    unittest.main()
