import hashlib
import tempfile
import unittest
from pathlib import Path
import ezdxf
from mechcad.dimension_consistency import audit

class Pilot(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'fixture.dxf'
        self.doc=ezdxf.new('R2010',units=4); self.m=self.doc.modelspace()
    def line(self,length=160,dim_end=None,angle=0,text='<>',aligned=False):
        self.f=self.m.add_line((0,0),(length,0))
        d=self.m.add_linear_dim(base=(0,10),p1=(0,0),p2=(length if dim_end is None else dim_end,0),angle=angle,text=text)
        d.render();self.d=d.dimension
        if aligned:self.d.dxf.dimtype=(self.d.dxf.dimtype&~15)|1
    def circle(self,r=20,dim_r=None,center=(0,0),dim_center=None,diameter=True):
        self.f=self.m.add_circle(center,r); fn=self.m.add_diameter_dim if diameter else self.m.add_radius_dim
        d=fn(center if dim_center is None else dim_center,radius=r if dim_r is None else dim_r,angle=45); d.render();self.d=d.dimension
    def report(self,expected=160,bindings=None,hash_override=None,tol=1e-6):
        self.doc.saveas(self.path); h=hashlib.sha256(self.path.read_bytes()).hexdigest()
        b=[dict(dimension_handle=self.d.dxf.handle,feature_handle=self.f.dxf.handle,expected_mm=expected)] if bindings is None else bindings
        result=audit(self.path,reviewed_sha256=h if hash_override is None else hash_override,bindings=b,numeric_tol_mm=tol)
        self.assertEqual(h,hashlib.sha256(self.path.read_bytes()).hexdigest()); self.assertEqual(result['drawing_acceptance'],'NOT_ASSESSED')
        return result
    def case(self,status,expected=160,code=None,**kwargs):
        r=self.report(expected,**kwargs)['results'][0];self.assertEqual(r['status'],status,r)
        if code:self.assertIn(code,r['findings'])
        return r
    def test_01_correct_linear(self):self.line();self.case('PASS_NUMERIC_SCOPE')
    def test_02_158_display_160(self):
        self.line(158,text='160');r=self.case('FAIL_NUMERIC_SCOPE',code='OVERRIDE_NUMERIC_MISMATCH');self.assertEqual(r['feature_geometry_mm'],158);self.assertEqual(r['literal_override_mm'],160)
    def test_03_forged_witness(self):self.line(158,160);self.case('FAIL_NUMERIC_SCOPE',code='WITNESS_FEATURE_MISMATCH')
    def test_04_same_length_wrong_place(self):
        self.line();self.d.dxf.defpoint2=(10,0,0);self.d.dxf.defpoint3=(170,0,0);self.case('FAIL_NUMERIC_SCOPE',code='WITNESS_FEATURE_MISMATCH')
    def test_05_matching_override_review(self):self.line(text='160');self.case('UNVERIFIED',code='EXPLICIT_TEXT_OVERRIDE')
    def test_06_dimension_scale_review(self):
        self.line()
        o=self.d.override();o['dimlfac']=2;o.commit();self.case('UNVERIFIED',code='UNSUPPORTED_DISPLAY_STYLE')
    def test_07_no_units(self):self.line();self.doc.header['$INSUNITS']=0;self.case('UNVERIFIED',code='UNITS_NOT_DECLARED_MM')
    def test_08_projected_line(self):self.line(angle=45);self.case('UNVERIFIED',code='PROJECTED_DIMENSION_NOT_FULL_LINE_LENGTH')
    def test_09_aligned(self):self.line(aligned=True);self.case('PASS_NUMERIC_SCOPE')
    def test_10_diameter(self):self.circle();self.case('PASS_NUMERIC_SCOPE',40)
    def test_11_radius(self):self.circle(diameter=False);self.case('PASS_NUMERIC_SCOPE',20)
    def test_12_wrong_circle_center(self):self.circle(dim_center=(1,0));self.case('FAIL_NUMERIC_SCOPE',40,code='WITNESS_FEATURE_MISMATCH')
    def test_13_wrong_circle_radius(self):self.circle(r=19,dim_r=20);self.case('FAIL_NUMERIC_SCOPE',40,code='GEOMETRY_DESIGN_MISMATCH')
    def test_14_hash_mismatch(self):
        self.line();self.assertRaises(ValueError,self.report,hash_override='0'*64)
    def test_15_missing_binding(self):
        self.line();self.case('UNVERIFIED',code='MISSING_MODELSPACE_HANDLE',bindings=[dict(dimension_handle=self.d.dxf.handle,feature_handle='FFFF',expected_mm=160)])
    def test_16_unmapped_not_accepted(self):
        self.line();d=self.m.add_linear_dim(base=(0,20),p1=(0,0),p2=(160,0));d.render();r=self.report();self.assertIn(d.dimension.dxf.handle,r['unmapped_modelspace_dimensions'])
    def test_17_wrong_plane(self):self.circle();self.f.dxf.extrusion=(0,1,0);self.case('UNVERIFIED',40)
    def test_18_invalid_tol(self):self.line();self.assertRaises(ValueError,self.report,tol=float('nan'))
    def test_19_duplicate_binding(self):
        self.line();b=dict(dimension_handle=self.d.dxf.handle,feature_handle=self.f.dxf.handle,expected_mm=160);self.assertRaises(ValueError,self.report,bindings=[b,b])
    def test_20_tolerance_text(self):self.line(text='160 ±0.1');self.case('UNVERIFIED',code='EXPLICIT_TEXT_OVERRIDE')

if __name__=='__main__':unittest.main()
