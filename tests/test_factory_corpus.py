import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from build_factory_corpus import parse_page, relative_target, build, MANUALS
HTML='''<html><div class="header"><span class="breadcrumb-part">Home</span><span class="breadcrumb-part">Example</span><span class="breadcrumb-part">2000</span><span class="breadcrumb-part">Car</span><span class="breadcrumb-part">Repair and Diagnosis</span><span class="breadcrumb-part">Subsystem</span><span class="breadcrumb-part">Torque Specifications</span></div><div class="main"><h1>Torque Specifications</h1><table><tr><th>Part</th><th>N*m</th></tr><tr><td rowspan="2">Example nut</td><td>10</td></tr><tr><td>12</td></tr></table><p>Torque: 10 N*m without SST</p><a href="../pages/2.html#step">Related</a><img src="../images/a.gif"></div></html>'''
class TestFactoryCorpus(unittest.TestCase):
    def test_source_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"pages").mkdir();p=root/"pages/1.html";p.write_text(HTML)
            s,t,passages,w=parse_page(p,"example",root,{1,2})
            self.assertEqual(s["links"][0]["targetId"],"example:page:2")
            self.assertTrue(s["links"][0]["targetExists"])
            self.assertFalse(s["diagrams"][0]["assetExists"])
            self.assertEqual(t[0]["kind"],"torque-table")
            self.assertEqual(t[0]["rows"][1][0]["rowspan"],"2")
            self.assertIn("torque",passages[0]["kinds"])
            self.assertEqual(s["scope"],["Subsystem"])
    def test_both_manuals_isolated_aliases_not_verified(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for folder in MANUALS.values():
                p=root/"manuals"/folder/"pages";p.mkdir(parents=True)
                for n in (1,2): (p/f"{n}.html").write_text(HTML)
            m=build(root,root/"out","a"*40)
            self.assertFalse(m["executionEnabled"])
            self.assertEqual(set(m["vehicles"]),set(MANUALS))
            for v in m["vehicles"].values():
                self.assertEqual(v["counts"]["pages"],2)
                self.assertEqual(v["counts"]["exact_table_alias_groups"],1)
            with self.assertRaises(ValueError): build(root,root/"out","a"*40)
    def test_ordered_procedure_evidence(self):
        html=HTML.replace("Torque Specifications","Installation").replace("<table>",'<ol class="ARABICNUM"><li><a name="step"></a>First<ol class="LOWERALPHA"><li>Substep<div class="NOTE">NOTE: example</div><img src="../images/a.gif"></li></ol><a href="#step">Repeat</a></li><li>Second</li></ol><table>',1)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"pages").mkdir(); p=root/"pages/1.html"; p.write_text(html)
            s,_,_,_=parse_page(p,"example",root,{1,2})
            proc=s["procedure"]
            self.assertEqual(proc["orderedItems"],3)
            self.assertFalse(proc["executionEnabled"])
            def flatten(nodes):
                for n in nodes:
                    yield n
                    yield from flatten(n.get("children",[]))
            nodes=list(flatten(proc["blocks"]))
            self.assertEqual(sum(n["kind"]=="ordered-list" for n in nodes),2)
            self.assertTrue(any(n["kind"]=="precaution" for n in nodes))
            self.assertTrue(any(n.get("href")=="#step" and n.get("targetExists") for n in nodes))
            self.assertTrue(any(n["kind"]=="illustration" and not n["assetExists"] for n in nodes))
    def test_technical_records_keep_step_scope(self):
        html=HTML.replace("Torque Specifications","Installation").replace("<table>",'<ol><li>Install assembly<ol><li>Install a new gasket.<p>Torque: 11 N*m (8 ft.*lbf)</p></li></ol></li><li>Install pulley<p>SST 09960-10010</p><p>Torque: 15 N*m</p></li><li>Add coolant.</li></ol><table>',1)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"pages").mkdir(); p=root/"pages/1.html"; p.write_text(html)
            s,_,_,_=parse_page(p,"example",root,{1,2})
            records=s["technicalRecords"]
            torque=[r for r in records if r["kind"]=="torque"]
            self.assertEqual(len(torque),2)
            self.assertEqual([r["values"][0]["value"] for r in torque],[11,15])
            self.assertNotEqual(torque[0]["stepId"],torque[1]["stepId"])
            self.assertEqual(torque[0]["values"][1]["unit"],"ft·lbf")
            tool=next(r for r in records if r["kind"]=="tool")
            self.assertEqual(tool["stepId"],torque[1]["stepId"])
            self.assertEqual(tool["toolNumbers"],["09960-10010"])
            self.assertTrue(any(r["kind"]=="replacement-part" and r["required"] is None for r in records))
            self.assertTrue(any(r["kind"]=="consumable" for r in records))
            self.assertTrue(all(not r["executionEnabled"] for r in records))
    def test_diagnostic_decisions_and_table_evidence(self):
        html=HTML.replace("Torque Specifications","Diagnostic Procedure DTC P0123").replace("<table>",'<ol><li><p>Is the result normal?</p><p><span>Yes:</span> Go to <a href="#next">2</a>.</p><p>No: Refer to <a href="../pages/2.html">test</a>.</p></li><li><a name="next"></a><p>Another question?</p><p>OK: Finish.</p><p>NG: Repeat.</p></li></ol><table>',1)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"pages").mkdir(); p=root/"pages/1.html"; p.write_text(html)
            s,_,_,_=parse_page(p,"example",root,{1,2})
            diag=s["diagnostic"]
            self.assertEqual(diag["codes"],["P0123"])
            self.assertEqual(len(diag["decisions"]),2)
            first=diag["decisions"][0]
            self.assertEqual(first["question"]["text"],"Is the result normal?")
            self.assertEqual([b["label"] for b in first["branches"]],["yes","no"])
            self.assertTrue(first["branches"][0]["references"][0]["targetExists"])
            self.assertEqual(first["branches"][1]["references"][0]["targetId"],"example:page:2")
            self.assertNotEqual(first["stepId"],diag["decisions"][1]["stepId"])
            self.assertEqual(diag["tables"][0]["rows"][1][0]["rowspan"],"2")
            self.assertFalse(diag["executionEnabled"])
    def test_relationship_report_is_vehicle_isolated(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            html=HTML.replace("Torque Specifications","Installation").replace("<table>",'<ol><li>Install sample<p>Torque: 10 N*m</p></li></ol><table>',1)
            for folder in MANUALS.values():
                p=root/"manuals"/folder/"pages"; p.mkdir(parents=True)
                (p/"1.html").write_text(html)
                (p/"2.html").write_text(HTML)
            m=build(root,root/"out","b"*40)
            for vehicle,v in m["vehicles"].items():
                self.assertEqual(v["counts"]["validated_sources"],2)
                self.assertEqual(v["counts"]["validated_step_associations"],1)
                report=json.loads((root/"out"/vehicle/"relationship-validation.json").read_text())
                self.assertFalse(report["executionEnabled"])
                rel=[x for entry in v["files"] if entry["path"].startswith("relationships-")
                     for x in json.loads((root/"out"/vehicle/entry["path"]).read_text())]
                directory=json.loads((root/"out"/vehicle/"source-directory.json").read_text())
                self.assertEqual(directory["relationshipCount"],len(rel))
                self.assertEqual(set(directory["sources"]),{vehicle+":page:1",vehicle+":page:2"})
                self.assertFalse(directory["executionEnabled"])
                self.assertTrue(all(x["sourceId"].startswith(vehicle+":") for x in rel))
                self.assertTrue(any(x.get("status")=="exact-scope-candidate" for x in rel))
    def test_reconciliation_merged_cells_and_context(self):
        from build_factory_corpus import expand_table_rows, normalize_table_row, torque_scope_candidates
        def cell(text,header=False,rs="1",cs="1"):
            return {"text":text,"header":header,"rowspan":rs,"colspan":cs}
        rows=[[cell("Part tightened",True,cs="2"),cell("N*m",True),cell("ft.*lbf",True)],
              [cell("Union nut",rs="2"),cell("without SST"),cell("15"),cell("11")],
              [cell("with SST"),cell("14"),cell("10")]]
        table={"rows":rows}
        grid=expand_table_rows(rows)
        a=normalize_table_row(table,2,grid)
        self.assertEqual(a["labels"],["Union nut","with SST"])
        self.assertEqual(a["values"][0]["value"],14)
        self.assertEqual(a["values"][0]["unit"],"N·m")
        self.assertEqual(a["values"][0]["cell"],[2,1])
        self.assertEqual(torque_scope_candidates(("Brakes","Specifications"),"Rear brake torque specifications","Union nut",[(("Brakes","Rear brake shoe"),["rear"]),(("Brakes","Front brake pad"),["front"]),(("Other","Rear brake shoe"),["other"])]),["rear"])
    def test_nonprocedure_anchor_index(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"pages").mkdir(); p=root/"pages/1.html"
            p.write_text(HTML.replace("<table>",'<a name="Brake%20System/"></a><table>',1))
            s,_,_,_=parse_page(p,"example",root,{1,2})
            self.assertIn("Brake%20System/",s["anchors"])
            self.assertNotIn("procedure",s)
    def test_fastener_operation_candidates(self):
        from build_factory_corpus import operation_candidates
        def rec(i,text,scope="Rear brake"):
            return {"id":str(i),"stepId":"step"+str(i),"procedureId":"proc"+str(i),"evidence":text,"scopeText":scope}
        records=[rec(1,"Tighten brake line union nut using SST. Torque: 14 N*m"),
                 rec(2,"Tighten brake line union nut without SST. Torque: 14 N*m"),
                 rec(3,"Tighten brake line union nut using SST. Torque: 14 N*m","Front brake"),
                 rec(4,"Tighten wheel nut using SST. Torque: 14 N*m")]
        matches=operation_candidates(["Brake line union nut","with SST"],records,"Rear brake torque specifications")
        self.assertEqual([m["technicalRecordId"] for m in matches],["1"])
        self.assertFalse(matches[0]["executionEnabled"])
        self.assertEqual(operation_candidates(["Nut"],records),[])
    def test_figure_torque_variant_isolation(self):
        html=HTML.replace("Torque Specifications</span>","Rear Brake</span>").replace("Subsystem","Component With Torque Specifications").replace("<table>",'<div class="imageHolder" id="figure-a"><span class="imageCaption">Model A</span><img src="../images/a.gif"></div><p>Tightening torque: N.m (kgf-m, ft-lb)</p><p>T1: 10 (1.0, 7.4)</p><div class="imageHolder" id="figure-b"><span class="imageCaption">Model B</span><img src="../images/b.gif"></div><p>Tightening torque: N.m (kgf-m, ft-lb)</p><p>T1: 20 (2.0, 14.8)</p><p>T: Refer to <a href="../pages/2.html">Installation</a>.</p><div class="imageHolder" id="figure-c"><img src="../images/c.gif"></div><p>T1: 30 (3.0, 22.1)</p><table>',1)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"pages").mkdir(); p=root/"pages/1.html"; p.write_text(html)
            s,_,_,_=parse_page(p,"example",root,{1,2})
            records=s["figureTorqueRecords"]
            callouts=[r for r in records if r["kind"]=="callout"]
            self.assertEqual(len(callouts),3)
            self.assertEqual([r["values"][0]["value"] for r in callouts if r["values"]],[10,20])
            self.assertNotEqual(callouts[0]["figure"]["figureId"],callouts[1]["figure"]["figureId"])
            self.assertEqual(callouts[1]["applicabilityEvidence"],"Model B")
            self.assertEqual(callouts[2]["references"][0]["targetId"],"example:page:2")
            self.assertTrue(all(not r["executionEnabled"] for r in records))
    def test_torque_range_and_angle_preservation(self):
        from build_factory_corpus import torque_values, torque_ranges, tightening_angles, comparable_nm
        text="Tighten: 12–18 N*m"
        self.assertEqual(torque_values(text),[])
        self.assertEqual(torque_ranges(text)[0]["minimum"],12)
        self.assertEqual(torque_ranges(text)[0]["maximum"],18)
        a=tightening_angles("Tightening angle: 60°±5°")
        self.assertEqual(a[0]["degrees"],60)
        self.assertEqual(a[0]["toleranceDegrees"],5)
        self.assertIsNone(comparable_nm(torque_values("10 N*m then 20 N*m"),"10 N*m then 20 N*m"))
        self.assertEqual(comparable_nm(torque_values("10 N*m"),"10 N*m"),10)
    def test_factory_criteria_and_next_sibling(self):
        html=HTML.replace("Torque Specifications","Diagnostic Procedure").replace("<table>",'<ol><li><span>CHECK SAMPLE</span><ol><li>Measure resistance.<table><tr><th>Specified Condition</th></tr><tr><td>Below 1 ohm</td></tr></table></li></ol><p>NG: Repair sample.</p><div class="imageHolder"></div><p>OK: Go to Next Step</p></li><li>Inspect next sample.</li></ol><table>',1)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"pages").mkdir(); p=root/"pages/1.html"; p.write_text(html)
            s,_,_,_=parse_page(p,"example",root,{1,2})
            dec=s["diagnostic"]["decisions"]
            self.assertEqual(len(dec),1)
            self.assertIsNone(dec[0]["question"])
            self.assertTrue(any(c["kind"]=="factory-table" and "Below 1 ohm" in c["text"] for c in dec[0]["criteria"]))
            self.assertEqual([b["label"] for b in dec[0]["branches"]],["ng","ok"])
            self.assertIn("candidateNextStepId",dec[0]["branches"][1])
            self.assertNotIn("candidateNextStepId",dec[0]["branches"][0])
    def test_illustration_relationships_keep_occurrence_scope(self):
        html=HTML.replace("Torque Specifications","Installation").replace("<table>",'<ol><li>First operation<div class="imageHolder" id="a"><span class="imageCaption">First illustration</span><img src="../images/shared.gif"></div></li><li>Second operation<div class="imageHolder" id="b"><span class="imageCaption">Second illustration</span><img src="../images/shared.gif"></div></li></ol><table>',1)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"pages").mkdir(); p=root/"pages/1.html"; p.write_text(html)
            s,_,_,_=parse_page(p,"example",root,{1,2})
            all_rel=s["illustrationRelationships"]
            self.assertEqual(len(all_rel),3)
            rel=[x for x in all_rel if x.get("stepId")]
            self.assertEqual(len(rel),2)
            page_rel=[x for x in all_rel if not x.get("stepId")]
            self.assertEqual(len(page_rel),1)
            self.assertEqual(page_rel[0]["association"],"procedure-only")
            self.assertEqual(len({x["diagramId"] for x in all_rel}),3)
            self.assertNotEqual(rel[0]["diagramId"],rel[1]["diagramId"])
            self.assertNotEqual(rel[0]["stepId"],rel[1]["stepId"])
            self.assertEqual(s["diagrams"][0]["label"],"First illustration")
            self.assertTrue(all(not x["executionEnabled"] for x in all_rel))
    def test_targeted_relationship_partitions_preserve_every_record(self):
        import json, hashlib
        from build_factory_corpus import write_json, write_targeted_indexes
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d); vehicle="example"
            evidence=[write_json(dest/"evidence-0000.json",[{"source":{"id":"example:page:1","page":1}},{"source":{"id":"example:page:3","page":3}}])]
            rel=[{"sourceId":"example:page:1","targetId":"example:page:3","recordId":"example:page:1:link:"+str(i),"status":"page-resolved","anchor":"é"*20} for i in range(9)]
            entries=write_targeted_indexes(dest,evidence,rel,vehicle,limit=500)
            partitions=[e for e in entries if e["path"].startswith("relationships-")]
            self.assertGreater(len(partitions),1)
            self.assertEqual([r for e in partitions for r in json.loads((dest/e["path"]).read_text())],rel)
            for e in partitions:
                raw=(dest/e["path"]).read_bytes()
                self.assertLessEqual(len(raw),500)
                self.assertEqual(e["sha256"],hashlib.sha256(raw).hexdigest())
            directory=json.loads((dest/"source-directory.json").read_text())
            for sid in ("example:page:1","example:page:3"):
                self.assertEqual(directory["sources"][sid]["evidence"],"evidence-0000.json")
                self.assertEqual(directory["sources"][sid]["relationships"],[e["path"] for e in partitions])
            with self.assertRaises(ValueError):
                write_targeted_indexes(dest,evidence,[{"sourceId":"foreign:page:1"}],vehicle)
            with self.assertRaises(ValueError):
                write_targeted_indexes(dest,evidence,rel,vehicle,limit=10)
    def test_unsafe_links(self):
        for p in ("https://example.com/x","../../../x","//example.com/a","../%2e%2e/x"):
            self.assertIsNone(relative_target(p,"pages"))
if __name__=="__main__": unittest.main()
