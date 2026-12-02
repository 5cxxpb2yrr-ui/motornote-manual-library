#!/usr/bin/env python3
"""Build vehicle-isolated V22 evidence corpus from the existing source HTML.
All extracted associations are candidates, not approved repair instructions.
"""
import argparse
from collections import defaultdict, Counter
import hashlib
import json
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote, urlsplit
from bs4 import BeautifulSoup

MANUALS = {
    "scion-xb": "scion-service-manual/2006 Scion xB Standard",
    "subaru-crosstrek": "subaru-service-manual/2019 Subaru Crosstrek Limited",
}
TORQUE = re.compile(r"\btorque\b|tightening\s+(?:torque|specification)", re.I)
UNIT = re.compile(r"\b(?:N\s*[·.*\-]?\s*m|kgf\s*[·.*\-]?\s*(?:cm|m)|(?:ft|in)\s*[.·*\-]?\s*(?:lbf|lbs?))\b", re.I)
NUM_UNIT = re.compile(r"\d+(?:\.\d+)?\s*(?:N\s*[·.*\-]?\s*m|kgf\s*[·.*\-]?\s*(?:cm|m)|(?:ft|in)\s*[.·*\-]?\s*(?:lbf|lbs?))\b", re.I)
SST = re.compile(r"\bSST\b|special\s+service\s+tool|special\s+tool", re.I)
def clean(s):
    return " ".join(s.split())
def digest(v):
    return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def source_id(vehicle,page):
    return f"{vehicle}:page:{page}"
def relative_target(href, folder):
    u=urlsplit(href)
    if u.scheme or u.netloc or not u.path:
        return None
    p=posixpath.normpath(posixpath.join(folder,unquote(u.path)))
    if p==".." or p.startswith("../") or p.startswith("/") or "\\" in p:
        return None
    return p

def extract_procedure(main, source, manual_root, page_ids):
    """Preserve ordered source evidence; containment is not verified applicability."""
    if not re.match(r"^Repair and Diagnosis", source["breadcrumbs"][4] if len(source["breadcrumbs"]) > 4 else ""):
        return None
    operation = source["breadcrumbs"][-1] if source["breadcrumbs"] else source["title"]
    if not re.search(r"\b(removal|installation|disassembly|reassembly|assembly|inspection|adjustment|replacement|procedure|bleeding|diagnos(?:is|tic)|testing|overhaul)\b", operation, re.I):
        return None
    def encode(node, path):
        from bs4 import NavigableString, Tag
        if isinstance(node, NavigableString):
            return {"kind":"text","text":str(node)}
        if not isinstance(node, Tag) or node.name in ("script","style"):
            return None
        kind = {"ol":"ordered-list","ul":"unordered-list","li":"item","img":"illustration","a":"reference","table":"table"}.get(node.name,"block")
        classes = node.get("class",[])
        if set(classes) & {"WARNING","CAUTION","NOTICE","NOTE","HINT"}:
            kind="precaution"
        row={"kind":kind,"tag":node.name,"id":source["id"]+":dom:"+path}
        for key in ("id","name","class","start","value","type","rowspan","colspan","alt"):
            if node.has_attr(key): row.setdefault("attributes",{})[key]=node[key]
        if node.name=="img":
            target=relative_target(node.get("src",""),"pages")
            row["assetPath"]=target
            row["assetExists"]=bool(target and (manual_root/target).is_file())
        if node.name=="a" and node.has_attr("href"):
            href=node["href"]; u=urlsplit(href)
            target=relative_target(href,"pages")
            match=re.fullmatch(r"pages/(\d+)\.html?",target or "",re.I)
            row["href"]=href
            row["anchor"]=unquote(u.fragment)
            if match:
                n=int(match.group(1)); row["targetId"]=source_id(source["id"].split(":")[0],n);row["targetExists"]=n in page_ids
            elif not u.path and not u.scheme and not u.netloc and u.fragment:
                row["targetId"]=source["id"]
                row["targetExists"]=bool(main.find(id=unquote(u.fragment)) or main.find(attrs={"name":unquote(u.fragment)}))
        row["children"]=[v for i,c in enumerate(node.children) if (v:=encode(c,path+"."+str(i))) is not None]
        return row
    blocks=[v for i,c in enumerate(main.children) if (v:=encode(c,str(i))) is not None]
    return {"id":source["id"]+":procedure","sourceId":source["id"],"operation":operation,
            "scope":source["scope"],"review":"candidate","executionEnabled":False,
            "blocks":blocks,"orderedItems":sum(li.find_parent("ol") is not None and li.parent.name=="ol" for li in main.find_all("li"))}


def parse_page(path, vehicle, manual_root, page_ids):
    raw=path.read_bytes()
    page=int(path.stem)
    sid=source_id(vehicle,page)
    soup=BeautifulSoup(raw,"lxml")
    main=soup.select_one("div.main")
    heading=(main or soup).find("h1")
    crumbs=[clean(x.get_text(" ",strip=True)) for x in soup.select(".breadcrumb-part")]
    title=clean(heading.get_text(" ",strip=True)) if heading else ""
    scope=crumbs[5:-1] if len(crumbs)>5 else []
    source={"id":sid,"page":page,"path":path.relative_to(manual_root).as_posix(),
            "sha256":hashlib.sha256(raw).hexdigest(),"title":title,"breadcrumbs":crumbs,
            "scope":scope,"review":"candidate","links":[],"diagrams":[]}
    source["anchors"]=sorted({str(tag[key]) for tag in soup.find_all(True) for key in ("id","name") if tag.has_attr(key) and isinstance(tag[key],str) and tag[key]})
    tables=[]; passages=[]; warnings=[]
    if main is None or not title:
        warnings.append({"sourceId":sid,"reason":"missing main content or title"})
        return source,tables,passages,warnings
    if b"\xef\xbf\xbd" in raw:
        warnings.append({"sourceId":sid,"reason":"replacement character in source"})
    for a in main.find_all("a",href=True):
        href=a["href"]; target=relative_target(href,"pages")
        match=re.fullmatch(r"pages/(\d+)\.html?",target or "",re.I)
        if match:
            n=int(match.group(1))
            source["links"].append({"targetId":source_id(vehicle,n),"anchor":urlsplit(href).fragment,
                                    "label":clean(a.get_text(" ",strip=True)),"targetExists":n in page_ids})
    for i,img in enumerate(main.find_all("img",src=True)):
        target=relative_target(img["src"],"pages")
        if not target or target.startswith("icons/"):
            continue
        figure=img.find_parent(["figure"])
        holder=img.find_parent("div",class_="imageHolder")
        caption=holder.select_one(".imageCaption") if holder else (figure.find("figcaption") if figure else None)
        source["diagrams"].append({"id":f"{sid}:image:{i}","path":target,
                "label":clean(caption.get_text(" ",strip=True)) if caption else clean(img.get("alt","")),
                "assetExists":(manual_root/target).is_file(),"calloutReview":"unverified",
                "figureId":holder.get("id") if holder else None,
                "figureAnchors":[a["name"] for a in holder.find_all("a",attrs={"name":True})] if holder else []})
    for i,t in enumerate(main.find_all("table")):
        if t.find_parent("table"):
            continue
        caption=t.find("caption")
        previous=t.find_previous(["h2","h3","h4","h5","h6"])
        context=clean(previous.get_text(" ",strip=True)) if previous else title
        # A factory table title is authoritative only within the current table boundary.
        for sibling in t.previous_siblings:
            if getattr(sibling,"name",None)=="table": break
            if "clsTableTitle" in (getattr(sibling,"attrs",{}) or {}).get("class",[]):
                context=clean(sibling.get_text(" ",strip=True)); break
        rows=[]
        for tr in t.find_all("tr"):
            if tr.find_parent("table") is not t:
                continue
            cells=[{"text":clean(c.get_text(" ",strip=True)),
                    "header":c.name=="th","rowspan":c.get("rowspan","1"),"colspan":c.get("colspan","1")}
                    for c in tr.find_all(["td","th"],recursive=False)]
            if cells: rows.append(cells)
        flat=" ".join(c["text"] for row in rows for c in row)
        if not rows: continue
        is_torque=bool((TORQUE.search(flat) or TORQUE.search(title) or TORQUE.search(context)) and (UNIT.search(flat) or NUM_UNIT.search(flat)))
        is_service=bool(re.search(r"service data|specifications|fluid capacities|problem symptoms",title,re.I))
        if not (is_torque or is_service): continue
        # Exact table aliases are review candidates; never merge individual fasteners by equal values.
        # Keep cell spans, units, and original row ordering for downstream structured reconciliation.
        fingerprint=digest([[[c["text"].casefold(),c["rowspan"],c["colspan"]] for c in row] for row in rows])
        tables.append({"id":f"{sid}:table:{i}","sourceId":sid,"kind":"torque-table" if is_torque else "service-table",
                       "context":context,"caption":clean(caption.get_text(" ",strip=True)) if caption else "",
                       "fingerprint":fingerprint,"rows":rows,"review":"candidate"})
    for i,node in enumerate(main.find_all(["li","p","div","span"])):
        if node.find_parent("table") or node.find(["li","p","div"]):
            continue
        value=clean(node.get_text(" ",strip=True))
        if not value or len(value)>2000: continue
        kinds=[]
        if NUM_UNIT.search(value) and (TORQUE.search(value) or re.search(r"tighten|install|SST",value,re.I)): kinds.append("torque")
        if SST.search(value): kinds.append("tool")
        if re.search(r"\b(?:WARNING|CAUTION|NOTICE|NOTE|HINT)\s*:",value): kinds.append("precaution")
        if not kinds: continue
        if node.name=="span" and node.find_parent(["li","p","div"]): continue
        passages.append({"id":f"{sid}:passage:{i}","sourceId":sid,"kinds":kinds,
                         "text":value,"review":"candidate"})
    procedure=extract_procedure(main,source,manual_root,page_ids)
    if procedure is not None: source["procedure"]=procedure
    source["technicalRecords"]=normalize_technical(source,tables)
    source["figureTorqueRecords"]=extract_figure_torques(main,source,manual_root,page_ids)
    source["illustrationRelationships"]=illustration_relationships(source)
    diagnostic=extract_diagnostics(main,source,page_ids)
    if diagnostic is not None: source["diagnostic"]=diagnostic
    return source,tables,passages,warnings


# Candidate normalization deliberately retains complete evidence and does not
# infer a fastener, required replacement, applicability, or torque range.
TORQUE_VALUE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(N\s*[·.*\-]?\s*m|kgf\s*[·.*\-]?\s*(?:cm|m)|(?:ft|in)\s*[.·*\-]*\s*lbf)\b",re.I)
SST_NUMBER = re.compile(r"\b\d{5}-\d{5}\b")
MATERIAL = re.compile(r"\b(?:coolant|brake fluid|engine oil|gear oil|transmission fluid|grease|sealant|adhesive|lubricant|solvent)\b",re.I)
REPLACEMENT = re.compile(r"\b(?:install|use|replace|renew)\b.{0,100}\bnew\b|\bnon[- ]reusable\b|\bdo not reuse\b",re.I)

# Retain expression boundaries; do not turn the upper endpoint into a target.
TORQUE_RANGE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:[-–—~〜]|to)\s*(\d+(?:\.\d+)?)\s*(N\s*[·.*\-]?\s*m|kgf\s*[·.*\-]?\s*(?:cm|m)|(?:ft|in)\s*[.·*\-]*\s*lb(?:f)?)\b",re.I)
ANGLE_VALUE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*°(?:\s*±\s*(\d+(?:\.\d+)?)\s*°?)?")
def torque_ranges(text):
    result=[]
    for m in TORQUE_RANGE.finditer(text):
        lo,hi=float(m[1]),float(m[2])
        result.append({"minimum":lo,"maximum":hi,"unitOriginal":m[3],"original":m[0],
                       "span":[m.start(),m.end()],"review":"candidate","executionEnabled":False})
    return result
def tightening_angles(text):
    if not re.search(r"\btighten\w*\b",text,re.I): return []
    return [{"degrees":float(m[1]),"toleranceDegrees":float(m[2]) if m[2] else None,
             "original":m[0],"span":[m.start(),m.end()],"review":"candidate","executionEnabled":False}
            for m in ANGLE_VALUE.finditer(text)]
def comparable_nm(values, evidence):
    # Compare only explicit, solitary SI targets without range, angle, variants,
    # or multiple distinct values. Alternate units are not separate SI targets.
    if torque_ranges(evidence) or tightening_angles(evidence): return None
    if re.search(r"\b(?:hybrid|model|except|stage|step|then|initial|final|temporarily)\b",evidence,re.I): return None
    nm=[v["value"] for v in values if v["unit"]=="N·m"]
    return nm[0] if len(nm)==1 else None


def torque_values(value):
    units={"nm":("N·m",1),"kgfcm":("kgf·cm",0.0980665),"kgfm":("kgf·m",9.80665),"ftlbf":("ft·lbf",1.355817948),"inlbf":("in·lbf",0.112984829)}
    result=[]
    range_spans=[r["span"] for r in torque_ranges(value)]
    for m in TORQUE_VALUE.finditer(value):
        if any(m.start()<end and m.end()>start for start,end in range_spans): continue
        key=re.sub(r"[^a-z]","",m[2].lower())
        unit,factor=units[key]
        number=float(m[1])
        result.append({"value":number,"unit":unit,"convertedNm":round(number*factor,6),"original":m[0],"span":[m.start(),m.end()]})
    return result

def normalize_technical(source,tables):
    records=[]
    proc=source.get("procedure")
    def emit(kind,anchor,evidence,step=None,**extra):
        records.append({"id":source["id"]+":technical:"+str(len(records)), "sourceId":source["id"],
                        "kind":kind,"evidenceAnchor":anchor,"evidence":evidence,
                        "procedureId":proc["id"] if proc and step else None,
                        "stepId":step,"association":"dom-containment" if step else "source-only",
                        "review":"candidate","executionEnabled":False,**extra})
    def own_text(node):
        if node["kind"]=="text": return node["text"]
        if node["kind"] in ("ordered-list","unordered-list","illustration","table","precaution"): return ""
        return " ".join(own_text(c) for c in node.get("children",[]))
    def inspect(node,step=None):
        # A nested ordered item starts a new scope. Never inherit a sibling's values.
        if node["kind"]=="ordered-list":
            for c in node.get("children",[]):
                if c["kind"]=="item": inspect_step(c)
                else: inspect(c,step)
            return
        if node["kind"]=="table": return
        for c in node.get("children",[]): inspect(c,step)
    def inspect_step(node):
        step=node["id"]
        value=clean(own_text(node))
        values=torque_values(value)
        ranges=torque_ranges(value)
        angles=tightening_angles(value)
        if (values or ranges) and TORQUE.search(value):
            emit("torque",step,value,step,values=values,ranges=ranges,fastener=None,applicability=None)
        if angles:
            emit("tightening-angle",step,value,step,angles=angles,fastener=None,applicability=None)
        if SST.search(value):
            numbers=list(dict.fromkeys(SST_NUMBER.findall(value)))
            emit("tool",step,value,step,toolNumbers=numbers)
        if MATERIAL.search(value):
            emit("consumable",step,value,step,mentions=list(dict.fromkeys(m.group(0) for m in MATERIAL.finditer(value))),quantity=None)
        if REPLACEMENT.search(value):
            emit("replacement-part",step,value,step,required=None)
        for c in node.get("children",[]): inspect(c,step)
    if proc:
        for node in proc["blocks"]: inspect(node)
    # Preserve original row and cell spans. Numeric-only cells require header
    # reconciliation; do not assign units or operations from neighboring rows.
    for table in tables:
        if table["kind"]!="torque-table": continue
        for i,row in enumerate(table["rows"]):
            if all(c["header"] for c in row): continue
            value=clean(" ".join(c["text"] for c in row))
            if not re.search(r"\d",value): continue
            emit("torque-table-row",table["id"]+":row:"+str(i),value,
                 tableId=table["id"],rowIndex=i,cells=row,values=torque_values(value),
                 fastener=None,applicability=None)
    return records


DTC_CODE = re.compile(r"\b[PCBU][0-9A-F]{4}\b",re.I)
DIAGNOSTIC_SCOPE = re.compile(r"diagnos|trouble code|symptom|DTC\b|troubleshoot",re.I)
BRANCH_LABEL = re.compile(r"^(yes|no|ok|ng|pass|fail)\s*[:：]",re.I)
def extract_diagnostics(main,source,page_ids):
    """Capture diagnostic evidence, never invent an executable decision edge."""
    crumbs=source["breadcrumbs"]
    if len(crumbs)<5 or not re.match(r"^Repair and Diagnosis",crumbs[4]): return None
    codes=list(dict.fromkeys(m.group(0).upper() for m in DTC_CODE.finditer(source["title"])))
    if not codes and not DIAGNOSTIC_SCOPE.search(" ".join(crumbs[5:])): return None
    proc=source.get("procedure")
    result={"id":source["id"]+":diagnostic","sourceId":source["id"],"codes":codes,
            "review":"candidate","executionEnabled":False,"decisions":[],"tables":[]}
    def links(tag):
        refs=[]
        for a in tag.find_all("a",href=True):
            href=a["href"]; u=urlsplit(href); target=relative_target(href,"pages")
            match=re.fullmatch(r"pages/(\d+)\.html?",target or "",re.I)
            row={"href":href,"label":clean(a.get_text(" ",strip=True)),"anchor":unquote(u.fragment)}
            if match:
                n=int(match.group(1)); row.update(targetId=source_id(source["id"].split(":")[0],n),targetExists=n in page_ids)
            elif not u.path and not u.scheme and not u.netloc and u.fragment:
                row.update(targetId=source["id"],targetExists=bool(main.find(id=unquote(u.fragment)) or main.find(attrs={"name":unquote(u.fragment)})))
            refs.append(row)
        return refs
    # Diagnostic tables retain header context, merged cells and per-cell links.
    for i,table in enumerate(main.find_all("table")):
        if table.find_parent("table"): continue
        rows=[]
        for tr in table.find_all("tr"):
            if tr.find_parent("table") is not table: continue
            cells=[{"text":clean(c.get_text(" ",strip=True)),"header":c.name=="th",
                    "rowspan":c.get("rowspan","1"),"colspan":c.get("colspan","1"),"references":links(c)}
                   for c in tr.find_all(["td","th"],recursive=False)]
            if cells: rows.append(cells)
        if rows: result["tables"].append({"id":source["id"]+":diagnostic-table:"+str(i),"rows":rows})
    if proc:
        def walk(nodes,ordered=False):
            for n in nodes:
                if n["kind"]=="item" and ordered: inspect(n)
                walk(n.get("children",[]),n["kind"]=="ordered-list")
        def descendants(n):
            yield n
            for c in n.get("children",[]): yield from descendants(c)
        def text_of(n):
            return clean(" ".join(x.get("text","") for x in descendants(n) if x["kind"]=="text"))
        def inspect(n):
            # Keep test criteria separate from literal questions; Scion uses
            # commands and expected-result tables rather than question marks.
            question=None; group=None; criteria=[]; title=None
            siblings=step_siblings.get(n["id"],[])
            def capture_tests(node):
                for x in descendants(node):
                    if x.get("tag")=="table":
                        headers=[text_of(c) for c in descendants(x) if c.get("tag")=="th"]
                        if any(re.search(r"specified condition|standard|expected|proceed to|result",h,re.I) for h in headers):
                            criteria.append({"kind":"factory-table","evidenceAnchor":x["id"],"headers":headers,"text":text_of(x)})
                if node.get("tag")=="ol":
                    for x in node.get("children",[]):
                        if x.get("tag")!="li": continue
                        parts=[text_of(c) for c in x.get("children",[]) if c["kind"]=="text" or c.get("tag") in ("span","p")]
                        value=clean(" ".join(parts))
                        if re.match(r"^(check|inspect|measure|confirm|verify|read|observe|proceed)\b",value,re.I):
                            criteria.append({"kind":"test-instruction","evidenceAnchor":x["id"],"text":value})
            for child in n.get("children",[]):
                if child["kind"]=="text" and not child["text"].strip(): continue
                if child.get("tag")=="span" and not title:
                    title={"text":text_of(child),"evidenceAnchor":child["id"]}
                if child.get("tag")=="ol":
                    capture_tests(child)
                    question=None; group=None; continue
                if child.get("tag")=="div" and "imageHolder" in child.get("attributes",{}).get("class",[]):
                    continue
                if child.get("tag")!="p":
                    question=None; group=None; continue
                value=text_of(child); match=BRANCH_LABEL.match(value)
                if not match and any(c["kind"]=="factory-table" and any("proceed to" in h.lower() for h in c.get("headers",[])) for c in criteria):
                    match=re.match(r"^([A-Z])\s*[:：]",value)
                if match:
                    if group is None:
                        group={"id":child["id"]+":decision","stepId":n["id"],
                               "question":question,"testTitle":title,"criteria":list(criteria),
                               "branches":[],"review":"candidate"}
                        result["decisions"].append(group)
                    refs=[{k:x[k] for k in ("href","anchor","targetId","targetExists") if k in x}
                          for x in descendants(child) if x["kind"]=="reference" and "href" in x]
                    branch={"label":match.group(1).lower(),"evidence":value,
                            "evidenceAnchor":child["id"],"references":refs}
                    if not refs and re.fullmatch(r"(?:yes|no|ok|ng|pass|fail|[a-z])\s*:\s*go to (?:the )?next step[. ]*",value,re.I) and n["id"] in siblings:
                        i=siblings.index(n["id"])
                        if i+1<len(siblings):
                            branch["candidateNextStepId"]=siblings[i+1]
                    group["branches"].append(branch)
                else:
                    question={"text":value,"evidenceAnchor":child["id"]} if "?" in value else None
                    group=None
        step_siblings={}
        def collect_lists(nodes):
            for x in nodes:
                if x["kind"]=="ordered-list":
                    ids=[c["id"] for c in x.get("children",[]) if c["kind"]=="item"]
                    for sid in ids: step_siblings[sid]=ids
                collect_lists(x.get("children",[]))
        collect_lists(proc["blocks"])
        walk(proc["blocks"])
    return result



def expand_table_rows(rows):
    """Expand merged cells while retaining original cell coordinates."""
    grid=[]; occupied={}
    for i,row in enumerate(rows):
        col=0
        for j,cell in enumerate(row):
            while (i,col) in occupied: col+=1
            try:
                rs=int(cell["rowspan"]); cs=int(cell["colspan"])
            except (ValueError,TypeError): return None
            if not 1<=rs<=1000 or not 1<=cs<=100 or i+rs>len(rows): return None
            for y in range(i,i+rs):
                for x in range(col,col+cs):
                    if (y,x) in occupied: return None
                    occupied[y,x]={"cell":cell,"origin":[i,j]}
            col+=cs
        grid.append([occupied.get((i,x)) for x in range(max((x for y,x in occupied if y==i),default=-1)+1)])
    return grid

def normalize_table_row(table,index,grid=None):
    if grid is None: return None
    row=grid[index]
    # Only explicit unit columns are used, and cell-level units override headers.
    headers={}
    for previous in grid[:index]:
        for col,entry in enumerate(previous):
            if entry and entry["cell"]["header"]:
                label=entry["cell"]["text"]
                vals=torque_values("1 "+label)
                if len(vals)==1 and clean(vals[0]["original"])==clean("1 "+label):
                    headers[col]=vals[0]["unit"]
    labels=[]; values=[]; ranges=[]; origins=set()
    for col,entry in enumerate(row):
        if not entry: continue
        cell=entry["cell"]; origin=tuple(entry["origin"])
        if cell["header"] or origin in origins: continue
        origins.add(origin)
        raw=cell["text"]
        if col in headers or torque_values(raw) or torque_ranges(raw):
            range_text=raw
            if col in headers and not torque_ranges(raw): range_text=raw+" "+headers[col]
            ranges.extend(dict(v,cell=list(origin),cellOriginal=raw) for v in torque_ranges(range_text))
            parsed=torque_values(raw)
            if not parsed and col in headers and re.fullmatch(r"\d+(?:\.\d+)?",raw):
                parsed=torque_values(raw+" "+headers[col])
            for v in parsed:
                values.append({"value":v["value"],"unit":v["unit"],"convertedNm":v["convertedNm"],"cell":list(origin),"original":raw})
        elif raw: labels.append(raw)
    return {"labels":labels,"values":values,"ranges":ranges,"review":"candidate","executionEnabled":False}

SCOPE_STOP={"torque","specifications","specification","service","data","system","assembly","subassembly","sub","of","the","and","at","with","without","bolt","nut","bolts","nuts","part","tightened","installation","removal"}
def scope_tokens(value):
    return set(re.findall(r"[a-z0-9]+",value.casefold()))-SCOPE_STOP

def torque_scope_candidates(scope,context,label,scope_index):
    # Compare only within the same first system. Do not equate torque values.
    if not scope: return []
    target=scope_tokens(context)
    label_tokens=scope_tokens(label)
    if not target: return []
    matches=[]
    for candidate,ids in scope_index:
        if not candidate or candidate[0].casefold()!=scope[0].casefold(): continue
        words=scope_tokens(candidate[-1])
        if any((side in target and opposite in words) or (side in label_tokens and opposite in words)
               for side,opposite in (("front","rear"),("rear","front"),("left","right"),("right","left"))): continue
        shared=target & words
        if len(shared)<2 or not target<=words: continue
        matches.extend(ids)
    return sorted(set(matches))



FASTENER_WORDS={"bolt","nut","screw","plug","stud","fastener","union"}
def operation_words(value):
    words=re.findall(r"[a-z0-9]+",value.casefold())
    return {{"bolts":"bolt","nuts":"nut","screws":"screw","plugs":"plug","studs":"stud"}.get(w,w) for w in words}
def sst_condition(value):
    if re.search(r"\bwithout\s+(?:using\s+)?SST\b",value,re.I): return "without"
    if re.search(r"\b(?:with|using)\s+SST\b",value,re.I): return "with"
    return None
def operation_candidates(labels,records,context=""):
    """Lexical evidence only. Never match by torque magnitude."""
    label=" ".join(labels)
    words=operation_words(label)
    fasteners=words & FASTENER_WORDS
    identity=words-SCOPE_STOP-FASTENER_WORDS-{"sst","using"}
    if not fasteners or not identity: return []
    condition=sst_condition(label)
    sides={"front","rear","left","right","lh","rh"}
    matches=[]
    for record in records:
        evidence=record["evidence"]
        tokens=operation_words(evidence)
        if not fasteners<=tokens or not identity<=tokens: continue
        if not re.search(r"\b(?:install|tighten|torque|secure)\w*\b",evidence,re.I): continue
        if condition!=sst_condition(evidence): continue
        relevant=(words|operation_words(context)) & sides
        actual=(tokens|operation_words(record.get("scopeText",""))) & sides
        if relevant and not relevant<=actual: continue
        if any(a in relevant and b in actual for a,b in (("front","rear"),("rear","front"),("left","right"),("right","left"),("lh","rh"),("rh","lh"))): continue
        matches.append({"stepId":record["stepId"],"procedureId":record["procedureId"],
                        "technicalRecordId":record["id"],"matchedWords":sorted(identity|fasteners),
                        "sstCondition":condition,"review":"candidate","executionEnabled":False})
    return matches


def validate_relationships(dest, shards, vehicle):
    """Audit generated relationships without promoting candidate evidence."""
    sources={}; procedures={}; anchors=defaultdict(set); scopes=defaultdict(list)
    counts=Counter(); issues=[]; links=[]; dtcs=defaultdict(list)
    inline_by_system=defaultdict(list)
    def rows():
        for shard in shards:
            if shard["path"].startswith("evidence-"):
                yield from json.loads((dest/shard["path"]).read_text(encoding="utf-8"))
    def walk(nodes,ordered=False):
        for n in nodes:
            yield n,ordered
            yield from walk(n.get("children",[]),n["kind"]=="ordered-list")
    def issue(kind,sid,rid):
        counts[kind]+=1
        issues.append({"kind":kind,"sourceId":sid,"recordId":rid})
    for row in rows():
        s=row["source"]; sid=s["id"]
        if not sid.startswith(vehicle+":page:") or sid in sources:
            raise ValueError("Duplicate or foreign source identity")
        sources[sid]=tuple(s["scope"])
        anchors[sid].update(s.get("anchors",[]))
        anchors[sid].update(unquote(a) for a in s.get("anchors",[]))
        for record in s.get("technicalRecords",[]):
            if s["scope"] and record["kind"]=="torque" and record["stepId"]:
                inline_by_system[s["scope"][0].casefold()].append(dict(record,scopeText=" ".join(s["scope"])))
        proc=s.get("procedure")
        if proc:
            steps=set(); nodes=set()
            for n,ordered in walk(proc["blocks"]):
                if "id" in n:
                    if n["id"] in nodes: raise ValueError("Duplicate DOM identity")
                    nodes.add(n["id"])
                if ordered and n["kind"]=="item": steps.add(n["id"])
                for key in ("id","name"):
                    a=n.get("attributes",{}).get(key)
                    if isinstance(a,str): anchors[sid].add(a)
            procedures[sid]=(proc["id"],steps)
            if s["scope"]: scopes[tuple(s["scope"])].append(proc["id"])
    scope_index=list(scopes.items())
    def reference(sid,rid,ref):
        target=ref.get("targetId")
        if not target:
            issue("unclassified_reference",sid,rid); return
        if target not in sources:
            issue("missing_reference_target",sid,rid); return
        counts["resolved_page_references"]+=1
        anchor=unquote(ref.get("anchor",""))
        status="page-resolved"
        if anchor:
            if anchor in anchors[target]:
                counts["resolved_anchor_references"]+=1; status="anchor-present"
            else:
                issue("anchor_needs_review",sid,rid); status="anchor-unverified"
        links.append({"sourceId":sid,"recordId":rid,"targetId":target,"anchor":anchor,"status":status})
    for row in rows():
        s=row["source"]; sid=s["id"]; proc=procedures.get(sid)
        table_ids={t["id"]:t for t in row["tables"]}
        table_grids={t["id"]:expand_table_rows(t["rows"]) for t in row["tables"] if t["kind"]=="torque-table"}
        seen=set()
        for i,ref in enumerate(s["links"]): reference(sid,sid+":link:"+str(i),ref)
        for t in s.get("technicalRecords",[]):
            rid=t["id"]
            if rid in seen or t["sourceId"]!=sid or t["executionEnabled"] is not False:
                raise ValueError("Invalid technical record identity or authorization")
            seen.add(rid)
            step=t.get("stepId")
            if step:
                if not proc or t["procedureId"]!=proc[0] or step not in proc[1]:
                    raise ValueError("Dangling technical step association")
                counts["validated_step_associations"]+=1
            if t["kind"]=="torque-table-row":
                table=table_ids.get(t.get("tableId"))
                if not table or not 0<=t["rowIndex"]<len(table["rows"]):
                    raise ValueError("Dangling torque table row")
                normalized=normalize_table_row(table,t["rowIndex"],table_grids[table["id"]])
                candidates=scopes.get(sources[sid],[])
                status="exact-scope-candidate" if candidates else "unassigned"
                if not candidates:
                    candidates=torque_scope_candidates(sources[sid],table["context"]," ".join(normalized["labels"]) if normalized else t["evidence"],scope_index)
                    if candidates: status="table-context-candidate"
                ops=operation_candidates(normalized["labels"],inline_by_system.get(sources[sid][0].casefold(),[]) if sources[sid] else [],table["context"]) if normalized else []
                if ops:
                    # Disagreement is a review signal, never choose a winning value.
                    target_nm=comparable_nm(normalized["values"]," ".join(normalized["labels"])) if not normalized["ranges"] else None
                    by_id={record["id"]:record for record in inline_by_system.get(sources[sid][0].casefold(),[])} if sources[sid] else {}
                    for op in ops:
                        rec=by_id[op["technicalRecordId"]]
                        other_nm=comparable_nm(rec["values"],rec["evidence"])
                        if target_nm is not None and other_nm is not None:
                            op["comparison"]={"tableNm":target_nm,"inlineNm":other_nm,"status":"discrepancy-candidate" if abs(target_nm-other_nm)>max(0.5,0.02*max(target_nm,other_nm)) else "within-comparison-tolerance"}
                            if op["comparison"]["status"]=="discrepancy-candidate": counts["torque_discrepancy_candidates"]+=1
                    counts["torque_rows_with_operation_candidates"]+=1
                    if len(ops)>1: counts["torque_rows_with_ambiguous_operations"]+=1
                    candidates=sorted(set(candidates)|{o["procedureId"] for o in ops})
                    status="operation-evidence-candidate"
                if normalized and normalized["ranges"]: counts["torque_rows_with_ranges"]+=1
                if normalized and normalized["values"]: counts["torque_rows_with_normalized_values"]+=1
                if status=="table-context-candidate": counts["torque_rows_with_context_candidates"]+=1
                links.append({"sourceId":sid,"recordId":rid,"candidateProcedureIds":candidates,
                              "normalizedRow":normalized,"operationCandidates":ops,"status":status})
                counts["torque_rows_with_scope_candidates" if candidates else "torque_rows_without_scope_candidates"]+=1
            if t["kind"] in ("torque","torque-table-row") and not t.get("fastener"):
                issue("fastener_needs_review",sid,rid)
        for rel in s.get("illustrationRelationships",[]):
            if rel["diagramId"] not in {x["id"] for x in s["diagrams"]}: raise ValueError("Dangling illustration identity")
            if rel.get("stepId") and (not proc or rel["stepId"] not in proc[1]): raise ValueError("Dangling illustration step")
            links.append(rel)
            counts["illustration_"+rel["kind"].replace("-","_")]+=1
            if rel.get("stepId"): counts["illustration_step_containment_candidates"]+=1
        diag=s.get("diagnostic")
        if diag:
            for code in diag["codes"]: dtcs[code].append(sid)
            for d in diag["decisions"]:
                if not proc or d["stepId"] not in proc[1]:
                    raise ValueError("Dangling diagnostic step")
                if not d["question"]:
                    if d.get("criteria"): counts["decisions_with_factory_test_criteria"]+=1
                    else: issue("decision_question_missing",sid,d["id"])
                for b in d["branches"]:
                    if b.get("candidateNextStepId"):
                        if b["candidateNextStepId"] not in proc[1]: raise ValueError("Dangling next-step candidate")
                        counts["diagnostic_next_step_candidates"]+=1
                    elif not b["references"]: issue("text_only_branch",sid,b["evidenceAnchor"])
                    for ref in b["references"]: reference(sid,b["evidenceAnchor"],ref)
            for table in diag["tables"]:
                for i,cells in enumerate(table["rows"]):
                    for j,cell in enumerate(cells):
                        for ref in cell["references"]: reference(sid,table["id"]+":"+str(i)+":"+str(j),ref)
        for image in s["diagrams"]:
            if not image["assetExists"]: issue("missing_diagram_asset",sid,image["id"])
    counts["unique_dtc_title_codes"]=len(dtcs)
    counts["validated_sources"]=len(sources)
    counts["validated_procedures"]=len(procedures)
    return {"review":"candidate","executionEnabled":False,"counts":dict(counts),"issues":issues},links,[{"code":code,"sourceIds":ids} for code,ids in sorted(dtcs.items())]



def extract_figure_torques(main,source,manual_root,page_ids):
    """Capture Subaru's figure-local textual torque legends, never guess callout identity."""
    if not any(re.search(r"components?\s+with\s+torque\s+specifications?",c,re.I) for c in source["breadcrumbs"]):
        return []
    records=[]; figure=None; units=None
    # A new figure, list item or intervening unrelated paragraph ends the prior legend.
    for node in main.find_all(["div","li","p","table"]):
        if node.name=="li":
            figure=None; units=None
        elif node.name=="table":
            figure=None; units=None
        elif node.name=="div" and "imageHolder" in node.get("class",[]):
            units=None
            img=node.find("img",src=True)
            target=relative_target(img["src"],"pages") if img else None
            caption=node.select_one(".imageCaption")
            figure={"figureId":node.get("id"),"assetPath":target,
                    "assetExists":bool(target and (manual_root/target).is_file()),
                    "caption":clean(caption.get_text(" ",strip=True)) if caption else "",
                    "anchors":[a["name"] for a in node.find_all("a",attrs={"name":True})]}
            records.append({"id":source["id"]+":figure-torque:"+str(len(records)),
                            "sourceId":source["id"],"figure":figure,"kind":"figure-evidence",
                            "review":"candidate","executionEnabled":False})
        elif node.name=="p" and figure:
            value=clean(node.get_text(" ",strip=True))
            if re.fullmatch(r"Tightening torque:\s*N[.·* ]m\s*\(kgf[-.·* ]m,\s*ft[-.·* ]lb(?:f)?\)",value,re.I):
                units=value; continue
            match=re.match(r"^(T\d*)\s*:\s*(.*)$",value,re.I)
            if not match or not units:
                units=None; continue
            label,raw=match.groups()
            parsed=re.fullmatch(r"(\d+(?:\.\d+)?)\s*\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\)",raw)
            refs=[]
            for a in node.find_all("a",href=True):
                target=relative_target(a["href"],"pages")
                n=re.fullmatch(r"pages/(\d+)\.html?",target or "",re.I)
                if n:
                    page=int(n.group(1)); refs.append({"targetId":source_id(source["id"].split(":")[0],page),
                      "anchor":unquote(urlsplit(a["href"]).fragment),"targetExists":page in page_ids})
            values=[{"value":float(v),"unit":u} for v,u in zip(parsed.groups(),("N·m","kgf·m","ft·lbf"))] if parsed else []
            records.append({"id":source["id"]+":figure-torque:"+str(len(records)),
                            "sourceId":source["id"],"figure":figure,"kind":"callout",
                            "callout":label.upper(),"evidence":value,"unitLegend":units,
                            "values":values,"references":refs,"fastener":None,
                            "applicabilityEvidence":figure["caption"],
                            "review":"candidate","executionEnabled":False})
    return records



def illustration_relationships(source):
    """Link exact image occurrences and step containment; never interpret pixels."""
    diagrams=source["diagrams"]
    proc=source.get("procedure")
    results=[]
    by_path=defaultdict(list)
    by_figure=defaultdict(list)
    for diagram in diagrams:
        by_path[diagram["path"]].append(diagram)
        if diagram.get("figureId"): by_figure[diagram["figureId"]].append(diagram)
    if proc:
        def walk(nodes,step=None,ordered=False,holder=None):
            for n in nodes:
                current=n["id"] if ordered and n["kind"]=="item" else step
                attrs=n.get("attributes",{})
                figure_id=attrs.get("id") if "imageHolder" in attrs.get("class",[]) else holder
                if n["kind"]=="illustration" and n.get("assetPath"):
                    candidates=[x for x in by_figure.get(figure_id,[]) if x["path"]==n["assetPath"]] if figure_id else by_path.get(n["assetPath"],[])
                    if len(candidates)==1:
                        results.append({"kind":"procedure-illustration","sourceId":source["id"],
                            "diagramId":candidates[0]["id"],"procedureId":proc["id"],"stepId":current,
                            "evidenceAnchor":n["id"],"association":"dom-containment" if current else "procedure-only",
                            "review":"candidate","executionEnabled":False})
                walk(n.get("children",[]),current,n["kind"]=="ordered-list",figure_id)
        walk(proc["blocks"])
    for record in source.get("figureTorqueRecords",[]):
        figure=record["figure"]
        candidates=[x for x in by_figure.get(figure.get("figureId"),[]) if x["path"]==figure["assetPath"]]
        if len(candidates)==1:
            results.append({"kind":"figure-torque-evidence","sourceId":source["id"],"diagramId":candidates[0]["id"],
                "figureTorqueRecordId":record["id"],"callout":record.get("callout"),
                "association":"figure-id-and-asset","review":"candidate","executionEnabled":False})
    return results


def write_json(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
    return {"path":path.name,"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"bytes":path.stat().st_size}

# Keep each relationship partition below the mobile retrieval ceiling.
# Index both origin and explicit target sources; do not invent reverse evidence.
RELATIONSHIP_LIMIT = 2 * 1024 * 1024

def write_targeted_indexes(dest, evidence_shards, relationships, vehicle, limit=RELATIONSHIP_LIMIT):
    if limit < 3:
        raise ValueError("Invalid partition limit")
    source_index = {}
    for shard in evidence_shards:
        if not re.fullmatch(r"evidence-\d{4}\.json",shard["path"]):
            continue
        for row in json.loads((dest/shard["path"]).read_text(encoding="utf-8")):
            source = row["source"]; sid = source["id"]
            if sid != source_id(vehicle,source["page"]) or sid in source_index:
                raise ValueError("Invalid or duplicate source directory identity")
            source_index[sid] = {"evidence":shard["path"],"relationships":[]}
    entries=[]; batch=[]; batch_sources=set(); size=3; count=0
    def flush():
        nonlocal batch,batch_sources,size
        if not batch: return
        name=f"relationships-{len(entries):04d}.json"
        entry=write_json(dest/name,batch)
        if entry["bytes"]>limit:
            raise ValueError("Relationship partition exceeded byte limit")
        entries.append(entry)
        for sid in sorted(batch_sources):
            source_index[sid]["relationships"].append(name)
        batch=[]; batch_sources=set(); size=3
    def identity(value):
        if not isinstance(value,str):
            raise ValueError("Invalid relationship source identity")
        match=re.fullmatch(re.escape(vehicle)+r":page:(\d+)(?::.*)?",value)
        if not match:
            raise ValueError("Foreign relationship identity")
        sid=source_id(vehicle,int(match.group(1)))
        if sid not in source_index:
            raise ValueError("Relationship source absent from directory")
        return sid
    for rel in relationships:
        related={identity(rel["sourceId"])}
        if rel.get("targetId"): related.add(identity(rel["targetId"]))
        for pid in rel.get("candidateProcedureIds",[]): related.add(identity(pid))
        for operation in rel.get("operationCandidates",[]):
            related.add(identity(operation["procedureId"]))
        encoded=json.dumps(rel,ensure_ascii=False,separators=(",",":")).encode("utf-8")
        if len(encoded)+3>limit:
            raise ValueError("Individual relationship exceeds partition limit")
        addition=len(encoded)+(1 if batch else 0)
        if size+addition>limit:
            flush(); addition=len(encoded)
        batch.append(rel); batch_sources.update(related); size+=addition; count+=1
    flush()
    if count!=len(relationships):
        raise ValueError("Relationship count mismatch")
    # Each record is stored once, in original order. Directory references may
    # point to the same partition from several source IDs.
    directory={"schemaVersion":1,"vehicleId":vehicle,"review":"candidate","executionEnabled":False,
               "relationshipCount":count,"sources":source_index}
    entries.append(write_json(dest/"source-directory.json",directory))
    return entries

def build(root,out,revision):
    if not re.fullmatch(r"[a-f0-9]{40}",revision):
        raise ValueError("Expected pinned 40-character corpus commit")
    if out.exists() and any(out.iterdir()):
        raise ValueError("Output directory must be empty")
    manifest={"schemaVersion":1,"corpusRevision":revision,"status":"candidate-only","executionEnabled":False,"vehicles":{}}
    for vehicle,folder in MANUALS.items():
        manual=root/"manuals"/folder
        pages=sorted((p for p in (manual/"pages").glob("*.html") if p.stem.isdecimal()),key=lambda p:int(p.stem))
        if not pages: raise ValueError(f"No pages for {vehicle}")
        ids={int(p.stem) for p in pages}
        if len(ids)!=len(pages): raise ValueError(f"Duplicate page IDs for {vehicle}")
        dest=out/vehicle; groups=defaultdict(list); scopes=defaultdict(list)
        counts=Counter(); shards=[]; rows=[]; warnings=[]
        for p in pages:
            source,tables,passages,issues=parse_page(p,vehicle,manual,ids)
            counts["pages"]+=1
            for figure_record in source.get("figureTorqueRecords",[]):
                counts["figure_torque_"+figure_record["kind"].replace("-","_")]+=1
                if figure_record.get("values"): counts["figure_torque_callouts_with_values"]+=1
                if figure_record.get("references"): counts["figure_torque_callouts_with_references"]+=1
            if "diagnostic" in source:
                diag=source["diagnostic"]
                counts["diagnostic_sources"]+=1
                counts["dtc_title_mentions"]+=len(diag["codes"])
                counts["diagnostic_tables"]+=len(diag["tables"])
                counts["diagnostic_decisions"]+=len(diag["decisions"])
                counts["diagnostic_branches"]+=sum(len(d["branches"]) for d in diag["decisions"])
            for record in source.get("technicalRecords",[]):
                counts["technical_"+record["kind"].replace("-","_")]+=1
                if record["stepId"]: counts["step_linked_technical_candidates"]+=1
            if "procedure" in source:
                counts["procedure_candidates"]+=1
                counts["ordered_procedure_items"]+=source["procedure"]["orderedItems"]
            counts["torque_tables"]+=sum(t["kind"]=="torque-table" for t in tables)
            counts["service_tables"]+=sum(t["kind"]=="service-table" for t in tables)
            counts["passages"]+=len(passages)
            counts["diagram_refs"]+=len(source["diagrams"])
            counts["missing_diagrams"]+=sum(not d["assetExists"] for d in source["diagrams"])
            counts["broken_page_links"]+=sum(not l["targetExists"] for l in source["links"])
            counts["source_warnings"]+=len(issues)
            warnings.extend(issues)
            if source["scope"]:
                scopes[tuple(source["scope"])].append(source["id"])
            for t in tables:
                if t["kind"]=="torque-table":
                    groups[t["fingerprint"]].append({"tableId":t["id"],"sourceId":source["id"],"scope":source["scope"]})
            rows.append({"source":source,"tables":tables,"passages":passages})
            if len(rows)>=250:
                shards.append(write_json(dest/f"evidence-{len(shards):04d}.json",rows));rows=[]
        if rows: shards.append(write_json(dest/f"evidence-{len(shards):04d}.json",rows))
        alias=[{"fingerprint":k,"members":v,"review":"candidate"} for k,v in sorted(groups.items()) if len(v)>1]
        scopes_data=[{"scope":list(k),"sourceIds":v} for k,v in sorted(scopes.items())]
        shards += [write_json(dest/"table-alias-candidates.json",alias),write_json(dest/"component-scope-index.json",scopes_data),write_json(dest/"source-warnings.json",warnings)]
        report,relationships,dtc_index=validate_relationships(dest,shards,vehicle)
        partitions=write_targeted_indexes(dest,shards,relationships,vehicle)
        shards += partitions+[write_json(dest/"relationship-validation.json",report),write_json(dest/"dtc-index.json",dtc_index)]
        counts["relationship_candidates"]=len(relationships)
        counts["relationship_partitions"]=sum(e["path"].startswith("relationships-") for e in partitions)
        counts["source_directory_entries"]=len(ids)
        if any(e["bytes"]>32*1024*1024 for e in shards):
            raise ValueError("Corpus object exceeds gateway limit")
        counts.update(report["counts"])
        counts["exact_table_alias_groups"]=len(alias)
        counts["component_scopes"]=len(scopes_data)
        manifest["vehicles"][vehicle]={"manualRoot":folder,"counts":dict(counts),"files":shards}
        print(vehicle,json.dumps(dict(counts),sort_keys=True),flush=True)
    write_json(out/"manifest.json",manifest)
    return manifest

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--revision",required=True)
    a=p.parse_args()
    build(a.root,a.output,a.revision)
