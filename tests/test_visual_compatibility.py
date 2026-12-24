import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import Mock
from family_os.core import ConsequenceEngine

class VisualCompatibilityTest(unittest.TestCase):
    def test_if_using_laptop_does_not_establish_adapter_compatibility(self):
        facts=[{'id':1,'kind':'object','subject':'black power adapter','raw_text':'Photo shows power adapter on desk','source':'reviewed_image','freshness':'current'}, {'id':2,'kind':'event','subject':'library visit','raw_text':'Using laptop at library tomorrow','source':'text_note','freshness':'current'}]
        candidate={'key':'prepare','message':'If you plan to use your laptop, set aside the black power adapter.','reason':'Laptop accessory','supporting_ids':[1,2],'assumptions':[],'missing_evidence':[],'relevance_start':None,'relevance_end':None,'importance':'low'}
        store=Mock()
        result=ConsequenceEngine()._validate_candidate(candidate,facts,store,datetime(2026,11,5,19,tzinfo=ZoneInfo('America/New_York')),False)
        self.assertIsNone(result)
        store.save_suggestion.assert_not_called()
