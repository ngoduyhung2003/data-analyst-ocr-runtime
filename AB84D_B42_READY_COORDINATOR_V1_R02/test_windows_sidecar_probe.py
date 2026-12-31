import json,tempfile,unittest,uuid
from pathlib import Path
from plan_protocol import Invalid
from windows_sidecar_probe import sidecar_summary,project_summary
from metered_legacy_slot import slot
class ProbeTests(unittest.TestCase):
    def test_safe_summary(self):
        d=sidecar_summary({'command':'secret omitted','args':['AB84_LOOP_SERVICE.py','watch'],'secret':'do not print'})
        self.assertEqual(d,{'LEGACY_RUNTIME_ARG':True,'WATCH_MODE_ARG':True,'COMMAND_FIELD_PRESENT':True,'ARG_COUNT':2})
    def test_bad_args(self):
        with self.assertRaises(Invalid):sidecar_summary({'args':'bad'})
    def test_grants(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);root=p/'workspace';name=str(uuid.uuid4())+'.json';grants=[f'read_file({root}/{slot.RULE})',f'read_file({root}/{slot.IN})',f'write_file({root}/{slot.OUT})']
            data={'sidecar':{'sidecarId':slot.SIDECAR},'permissionGrants':{'permissionGrants':{'allow':grants}}}
            (p/name).write_text(json.dumps(data));self.assertEqual(project_summary(p,root)['EXACT_GRANTS_COUNT'],1)
            data['permissionGrants']['permissionGrants']['allow'].append('shell(*)');(p/name).write_text(json.dumps(data));self.assertEqual(project_summary(p,root)['EXACT_GRANTS_COUNT'],0)
if __name__=='__main__':unittest.main()
