#!/usr/bin/env python3
"""
PrintFit Label -> Bambu Studio 3MF generator (offline).
Mounting: none (plain label, default), holes (2 screw/tie holes), cable_clip, or cable_zip_ties. Border is optional.

Needs only: Python 3.8+ (tkinter ships with it) and OpenSCAD installed locally.
It runs your PrintFit OpenSCAD model with the chosen parameters, then packs the
result into a .3mf that Bambu Studio opens directly. By default the label is
written as ONE object with TWO parts (plate+clip / text+border), so you can give
them different filaments. No internet connection is used.

  GUI:  python printfit_label_3mf.py
  CLI:  python printfit_label_3mf.py --text "NAS" --out nas.3mf
        python printfit_label_3mf.py --text "Router" --set mounting=cable_zip_ties \
               --set font_size=4.5 --bed 180x180 --out router.3mf
"""
import argparse, math, os, re, shutil, struct, subprocess, sys, tempfile, threading
import zipfile, queue

# --------------------------------------------------------------------------
# The OpenSCAD model: your code, unchanged except for the `export_layer`
# switch (marked "EXPORT PATCH") that lets the tool export plate and ink
# (text + border) as separate meshes.
# --------------------------------------------------------------------------
SCAD = r'''
/*
PrintFit Cable 5 mm Labels - V2 width fix, 2026-10-23.
Units: mm. Cable axis Z; label face +Z; push the installed cable from -X.
Print as exported, flat on Z=0. PETG is a prototype assumption, not a
tested retention/fatigue rating. Identification tag only.
*/
$fn = 96;
part = "label";
mounting = "none"; // none | holes | cable_clip | cable_zip_ties
hole_diameter = 2;
hole_edge_offset = 7;
cable_outer_diameter = 5;
label_text = "Router";
font_name = "Liberation Sans:style=Bold";
font_size = 4;
text_height = 0.6;
text_style = "raised";
engraving_depth = 0.6;
automatic_width = true;
manual_width = 32;
label_height = 12;
base_thickness = 2;
horizontal_margin = 4;
corner_radius = 1.5;
character_width_factor = 1.0;
border_enabled = true;
border_width = 0.8;
border_height = 0.4;
border_inset = 0.8;
clip_radial_clearance = 0.15;
clip_mouth = 4.2;
clip_wall = 1.2;
clip_axial_width = 3.2;
tie_width = 2.5;
tie_thickness = 1;
tie_clearance = 0.3;
saddle_radial_clearance = 0.15;

export_layer = "all"; // EXPORT PATCH: all | body | ink
eps = 0.02;
support_wall = 1.2;
edge_chamfer = 0.25;
// Engraving never cuts through: always leave a 0.2 mm floor.
engr = min(engraving_depth, base_thickness-0.2);
if (text_style=="engraved" && engr<engraving_depth)
    echo(str("NOTE: engraving depth limited to ",engr," mm by the base thickness"));
assert(abs(cable_outer_diameter-5)<0.00001,
       "This addition is scoped to a 5 mm OUTSIDE cable diameter only.");
assert(part=="label" || part=="fit_samples");
assert(mounting=="none" || mounting=="holes" || mounting=="cable_clip" || mounting=="cable_zip_ties");
assert(hole_diameter>0 && hole_edge_offset>0);
assert(text_style=="raised" || text_style=="engraved");
assert(base_thickness>=0.5, "Base thickness must be at least 0.5 mm.");
assert(engraving_depth<=0.8);
assert(clip_wall>=1.2 && clip_axial_width>=3.2);
assert(clip_radial_clearance>=0.05 && clip_radial_clearance<=0.25);
assert(clip_mouth>=4 && clip_mouth<=4.4);
assert(tie_width>=2 && tie_width<=3 && tie_thickness>=0.8 && tie_thickness<=1.2);
assert(tie_clearance>=0.2 && tie_clearance<=0.4);

if (part=="fit_samples") fit_samples();
else cable_label();

function clip_ri(g) = cable_outer_diameter/2+g;
function clip_ro(g) = clip_ri(g)+clip_wall;
function strap_h(c) = tie_width+2*c+2*support_wall;
function strap_slot_x(c) = cable_outer_diameter/2+saddle_radial_clearance
                           +support_wall+(tie_thickness+2*c)/2;
function strap_rear(c) = strap_slot_x(c)+(tie_thickness+2*c)/2+support_wall;
function tag_left(mode,g,c) = (mode=="none" || mode=="holes") ? 0 :
    (mode=="cable_clip" ? clip_ro(g) : strap_rear(c))-0.6;
function text_width_units(s,i=0) = i>=len(s) ? 0 :
    ((s[i]=="W" || s[i]=="M" || s[i]=="w" || s[i]=="m" || s[i]=="@") ? 1.5 : 1)
    +text_width_units(s,i+1);

module rr(w,h,r) {
    assert(w>2*r && h>2*r);
    hull() for (sx=[-1,1],sy=[-1,1])
        translate([sx*(w/2-r),sy*(h/2-r)]) circle(r=r);
}

module text_at(cx,caption,size) {
    translate([cx,0]) text(caption,size=size,font=font_name,
                           halign="center",valign="center");
}

module hole_cuts(cx,w) {
    for (sx=[-1,1])
        translate([cx+sx*(w/2-hole_edge_offset),0,-1])
            cylinder(d=hole_diameter,h=base_thickness+max(text_height,border_height)+2,$fn=64);
}

module plate(w,h,left,caption,size,holes=false) {
    cx=left+w/2;
    difference() {
    union() {
    if (export_layer!="ink")                         // EXPORT PATCH
    difference() {
        translate([cx,0,0]) linear_extrude(height=base_thickness)
            rr(w,h,min(corner_radius,h/4));
        if (text_style=="engraved")
            translate([0,0,base_thickness-engr])
                linear_extrude(height=engr+eps)
                    text_at(cx,caption,size);
    }
    if (export_layer!="body") {                      // EXPORT PATCH
    if (text_style=="raised")
        color("black") translate([0,0,base_thickness-eps])
            linear_extrude(height=text_height+eps) text_at(cx,caption,size);
    if (border_enabled)
        color("black") translate([cx,0,base_thickness-eps])
            linear_extrude(height=border_height+eps)
                difference() {
                    offset(delta=-border_inset) rr(w,h,min(corner_radius,h/4));
                    offset(delta=-border_inset-border_width)
                        rr(w,h,min(corner_radius,h/4));
                }
    }
    }
    if (holes) hole_cuts(cx,w);
    }
}

module clip_profile(g,mouth) {
    ri=clip_ri(g); rm=ri+clip_wall/2;
    alpha=180-asin((mouth+clip_wall)/(2*rm));
    steps=64;
    for (i=[0:steps-1]) hull() {
        for (a=[-alpha+2*alpha*i/steps,-alpha+2*alpha*(i+1)/steps])
            translate([rm*cos(a),rm*sin(a)]) circle(d=clip_wall,$fn=32);
    }
}

module bore_edge_relief(ri,h) {
    translate([0,0,-eps]) cylinder(h=edge_chamfer+eps,
                                     r1=ri+edge_chamfer+eps,r2=ri);
    translate([0,0,h-edge_chamfer]) cylinder(h=edge_chamfer+eps,
                                           r1=ri,r2=ri+edge_chamfer+eps);
}

module cable_clip(g,mouth,left) {
    difference() {
        union() {
            linear_extrude(height=clip_axial_width) clip_profile(g,mouth);
            translate([clip_ro(g)-0.4,-1.2,0])
                cube([left+1.2-(clip_ro(g)-0.4),2.4,base_thickness]);
        }
        bore_edge_relief(clip_ri(g),clip_axial_width);
    }
}

module strap_slot(c,side_expansion=0) {
    rr(tie_thickness+2*c+2*side_expansion,tie_width+2*c,0.2);
}

module zip_saddle(c) {
    ri=cable_outer_diameter/2+saddle_radial_clearance;
    h=strap_h(c); back=strap_rear(c); front=0.25; half_y=3.8;
    difference() {
        translate([(front+back)/2,0,0]) linear_extrude(height=h)
            rr(back-front,2*half_y,0.6);
        translate([0,0,-eps]) cylinder(h=h+2*eps,r=ri);
        bore_edge_relief(ri,h);
        translate([strap_slot_x(c),0,h/2]) rotate([90,0,0])
            linear_extrude(height=2*half_y+2,center=true) strap_slot(c);
        for (side=[-1,1]) hull() {
            translate([strap_slot_x(c),side*(half_y-0.4),h/2]) rotate([90,0,0])
                linear_extrude(height=eps,center=true) strap_slot(c);
            translate([strap_slot_x(c),side*(half_y+eps),h/2]) rotate([90,0,0])
                linear_extrude(height=eps,center=true) strap_slot(c,0.2);
        }
    }
}

module cable_label(mode=mounting,caption=label_text,g=clip_radial_clearance,
                   mouth=clip_mouth,c=tie_clearance,coupon=false) {
    requested_size=coupon ? 3.2 : font_size;
    text_units=text_width_units(caption)*character_width_factor;
    // With holes, keep the text clear of them (hole edge + 1.5 mm).
    side_margin=(mode=="holes" && !coupon)
        ? max(horizontal_margin,hole_edge_offset+hole_diameter/2+1.5) : horizontal_margin;
    estimated=text_units*requested_size+2*side_margin;
    w=coupon ? 20 : (automatic_width ? max(20,estimated) : manual_width);
    manual_text_margin=max(horizontal_margin/2,
                          border_enabled ? border_inset+border_width+0.4 : 1.6,
                          (mode=="holes" && !coupon) ? hole_edge_offset+hole_diameter/2+1 : 0);
    available_text_width=w-2*manual_text_margin;
    size=(coupon || automatic_width) ? requested_size
         : min(requested_size,available_text_width/text_units);
    assert(coupon || manual_width>=20, "Manual label width must be at least 20 mm.");
    if (!coupon && size<2.5)
        echo("WARNING: text is very small at this manual width.");
    if (!coupon) echo(label_plate_width_mm=w,effective_text_size_mm=size,
                     automatic_width_enabled=automatic_width);
    if (!coupon && size<requested_size)
        echo("Text reduced to fit the selected manual width. Check legibility before printing.");
    h=coupon ? 10 : max(label_height,2*(border_inset+border_width)+size+2);
    left=tag_left(mode,g,c);
    if (mode=="holes" && !coupon && (hole_edge_offset<hole_diameter/2 || w<2*hole_edge_offset))
        echo("WARNING: holes fall outside the plate or overlap; check hole size/offset.");
    union() {
        plate(w,h,left,caption,size,mode=="holes" && !coupon);
        if (export_layer!="ink" && (mode=="cable_clip" || mode=="cable_zip_ties"))  // EXPORT PATCH
            if (mode=="cable_clip") cable_clip(g,mouth,left);
            else zip_saddle(c);
    }
}

module fit_samples() {
    for (i=[0:2]) translate([0,i*16,0])
        cable_label("cable_clip",str("C",10+20*i),0.05+0.10*i,4+0.2*i,0.3,true);
    for (i=[0:2]) translate([38,i*16,0])
        cable_label("cable_zip_ties",str("F",20+10*i),0.15,4.2,0.2+0.1*i,true);
}
'''

# (key, kind, default, tab, label, choices)
P = [
 ("label_text","str","Router","Text","Label text",None),
 ("font_name","str","Liberation Sans:style=Bold","Text","Font name",None),
 ("font_size","float",4.0,"Text","Font size (3-6)",None),
 ("text_height","float",0.6,"Text","Text height (0.4-1)",None),
 ("text_style","choice","raised","Text","Text style",["raised","engraved"]),
 ("engraving_depth","float",0.6,"Text","Engraving depth (0.4-0.8)",None),
 ("automatic_width","bool",True,"Label size","Automatic width",None),
 ("manual_width","float",32.0,"Label size","Manual width (min 20)",None),
 ("label_height","float",12.0,"Label size","Label height (10-20)",None),
 ("base_thickness","float",2.0,"Label size","Base thickness (min 0.5)",None),
 ("horizontal_margin","float",4.0,"Label size","Horizontal margin (3-8)",None),
 ("corner_radius","float",1.5,"Label size","Corner radius (1-3)",None),
 ("character_width_factor","float",1.0,"Label size","Character width factor (0.9-1.2)",None),
 ("border_enabled","bool",True,"Border","Border ON (untick for no border)",None),
 ("border_width","float",0.8,"Border","Border width (0.8-1.2)",None),
 ("border_height","float",0.4,"Border","Border height (0.4-0.8)",None),
 ("border_inset","float",0.8,"Border","Border inset (0.8-1.4)",None),
 ("mounting","choice","none","Mounting","Mounting (none = plain label)",["none","holes","cable_clip","cable_zip_ties"]),
 ("hole_diameter","float",2.0,"Mounting","Hole diameter (holes mode)",None),
 ("hole_edge_offset","float",7.0,"Mounting","Hole centre distance from edge (holes mode)",None),
 ("clip_radial_clearance","float",0.15,"Mounting","Clip radial clearance (0.05-0.25)",None),
 ("clip_mouth","float",4.2,"Mounting","Clip mouth (4-4.4)",None),
 ("clip_wall","float",1.2,"Mounting","Clip wall (1.2-1.6)",None),
 ("clip_axial_width","float",3.2,"Mounting","Clip axial width (3.2-4)",None),
 ("tie_width","float",2.5,"Mounting","Zip tie width (2-3)",None),
 ("tie_thickness","float",1.0,"Mounting","Zip tie thickness (0.8-1.2)",None),
 ("tie_clearance","float",0.3,"Mounting","Zip tie clearance/side (0.2-0.4)",None),
 ("saddle_radial_clearance","float",0.15,"Mounting","Saddle radial clearance (0.1-0.25)",None),
 ("part","choice","label","Output","Part",["label","fit_samples"]),
]
PDEF = {p[0]: p[2] for p in P}

BEDS = {"256 x 256 (X1 / P1 / A1)":(256,256), "180 x 180 (A1 mini)":(180,180),
        "350 x 320 (H2D)":(350,320)}

# ------------------------------------------------------------------ OpenSCAD
def find_openscad(user=None):
    cands = [user, os.environ.get("OPENSCAD")]
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.path.join(os.environ.get("LOCALAPPDATA",""),"Programs")):
            if base:
                cands += [os.path.join(base,"OpenSCAD","openscad.com"),
                          os.path.join(base,"OpenSCAD (Nightly)","openscad.com"),
                          os.path.join(base,"OpenSCAD","openscad.exe")]
    elif sys.platform == "darwin":
        cands.append("/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD")
    for name in ("openscad.com","openscad","openscad-nightly"):
        cands.append(shutil.which(name))
    for c in cands:
        if c and os.path.isfile(c):
            if c.lower().endswith("openscad.exe"):       # console build next to it
                com = c[:-4] + ".com"
                if os.path.isfile(com): return com
            return c
    return None

def scad_literal(v):
    if isinstance(v, bool): return "true" if v else "false"
    if isinstance(v, (int, float)): return repr(float(v))
    return '"' + str(v).replace("\\","\\\\").replace('"','\\"') + '"'

def run_scad(exe, scad_path, params, layer, out_stl, log):
    cmd = [exe, "-o", out_stl, "-D", f"export_layer={scad_literal(layer)}"]
    for k, v in params.items():
        cmd += ["-D", f"{k}={scad_literal(v)}"]
    try:
        h = subprocess.run([exe,"--help"],capture_output=True,text=True,timeout=20)
        if "--backend" in (h.stdout+h.stderr):
            cmd.append("--backend=manifold")          # much faster when available
    except Exception:
        pass
    cmd.append(scad_path)
    log(f"[{layer}] running OpenSCAD ...")
    r = subprocess.run(cmd, capture_output=True, text=True)
    for line in (r.stdout + r.stderr).splitlines():
        if line.strip(): log("   " + line)
    out = r.stdout + r.stderr
    errs = [l.strip() for l in out.splitlines() if l.strip().startswith("ERROR:")]
    if errs:
        raise RuntimeError(errs[0][6:].strip())      # real OpenSCAD error, e.g. a failed assertion
    if "top level object is empty" in out.lower():
        return False                       # layer has no geometry (e.g. engraved text, no border)
    if r.returncode != 0 or not os.path.isfile(out_stl):
        raise RuntimeError("OpenSCAD failed (see log above).")
    return True

# ------------------------------------------------------------------ STL read
def read_stl(path):
    data = open(path,"rb").read()
    tris = []
    if data[:5].lower() == b"solid" and b"facet" in data[:2000]:
        vs = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        pts = [(float(a),float(b),float(c)) for a,b,c in vs]
        tris = [pts[i:i+3] for i in range(0,len(pts)-2,3)]
    else:
        n = struct.unpack("<I", data[80:84])[0]
        for i in range(n):
            f = struct.unpack("<12fH", data[84+i*50:84+(i+1)*50])
            tris.append([f[3:6],f[6:9],f[9:12]])
    idx, verts, faces = {}, [], []
    for t in tris:
        f = []
        for p in t:
            key = (round(p[0],5),round(p[1],5),round(p[2],5))
            if key not in idx:
                idx[key] = len(verts); verts.append(key)
            f.append(idx[key])
        if len(set(f)) == 3: faces.append(tuple(f))
    return verts, faces

# ------------------------------------------------------------------ 3MF write
def mesh_xml(oid, name, verts, faces):
    o = [f' <object id="{oid}" name="{name}" type="model">\n  <mesh>\n   <vertices>\n']
    o += [f'    <vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>\n' for x,y,z in verts]
    o.append('   </vertices>\n   <triangles>\n')
    o += [f'    <triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a,b,c in faces]
    o.append('   </triangles>\n  </mesh>\n </object>\n')
    return "".join(o)

def write_3mf(path, name, parts, bed, log):
    """parts: list of (partname, verts, faces, filament_no)."""
    allv = [v for _,vs,_,_ in parts for v in vs]
    mn = [min(v[i] for v in allv) for i in range(3)]
    mx = [max(v[i] for v in allv) for i in range(3)]
    tx = bed[0]/2 - (mn[0]+mx[0])/2
    ty = bed[1]/2 - (mn[1]+mx[1])/2
    tz = -mn[2]
    log(f"Model size: {mx[0]-mn[0]:.2f} x {mx[1]-mn[1]:.2f} x {mx[2]-mn[2]:.2f} mm")
    if mx[0]-mn[0] > bed[0] or mx[1]-mn[1] > bed[1]:
        log(f"NOTE: model is larger than the {bed[0]:.0f} x {bed[1]:.0f} mm bed - cut/scale it in Bambu Studio.")
    res, cfg = "", ""
    if len(parts) == 1:
        pn, vs, fs, fil = parts[0]
        res = mesh_xml(1, name, vs, fs)
        build_id = 1
        cfg = (f' <object id="1">\n  <metadata key="name" value="{name}"/>\n'
               f'  <metadata key="extruder" value="{fil}"/>\n </object>\n')
    else:
        for i,(pn,vs,fs,fil) in enumerate(parts, start=1):
            res += mesh_xml(i, pn, vs, fs)
        asm = len(parts) + 1
        res += f' <object id="{asm}" name="{name}" type="model">\n  <components>\n'
        res += "".join(f'   <component objectid="{i}"/>\n' for i in range(1,len(parts)+1))
        res += '  </components>\n </object>\n'
        build_id = asm
        cfg = (f' <object id="{asm}">\n  <metadata key="name" value="{name}"/>\n'
               f'  <metadata key="extruder" value="{parts[0][3]}"/>\n')
        for i,(pn,vs,fs,fil) in enumerate(parts, start=1):
            cfg += (f'  <part id="{i}" subtype="normal_part">\n'
                    f'   <metadata key="name" value="{pn}"/>\n'
                    f'   <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
                    f'   <metadata key="extruder" value="{fil}"/>\n  </part>\n')
        cfg += ' </object>\n'
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n'
      '<model unit="millimeter" xml:lang="en-US" '
      'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
      'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">\n'
      ' <metadata name="Application">PrintFitLabelTool</metadata>\n'
      ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
      f' <resources>\n{res} </resources>\n <build>\n'
      f'  <item objectid="{build_id}" transform="1 0 0 0 1 0 0 0 1 {tx:.4f} {ty:.4f} {tz:.4f}" printable="1"/>\n'
      ' </build>\n</model>\n')
    ct = ('<?xml version="1.0" encoding="UTF-8"?>\n'
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
      ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
      ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
      ' <Default Extension="config" ContentType="text/xml"/>\n</Types>\n')
    rels = ('<?xml version="1.0" encoding="UTF-8"?>\n'
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
      ' <Relationship Target="/3D/3dmodel.model" Id="rel0" '
      'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n</Relationships>\n')
    settings = f'<?xml version="1.0" encoding="UTF-8"?>\n<config>\n{cfg}</config>\n'
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config", settings)
    log(f"Wrote {path}")

# ------------------------------------------------------------------ pipeline
def generate(params, out, exe=None, two_colour=True, body_fil=1, ink_fil=2,
             bed=(256,256), log=print):
    exe = find_openscad(exe)
    if not exe:
        raise RuntimeError("OpenSCAD not found. Install it from openscad.org or set its path.")
    log("Tool version: v7 (base thickness min 0.5, no text length limit, holes option)")
    log(f"Using {exe}")
    with tempfile.TemporaryDirectory() as td:
        scad = os.path.join(td, "label.scad")
        open(scad, "w", encoding="utf-8").write(SCAD)
        name = re.sub(r"[^\w\- ]", "_", str(params.get("label_text","label"))) or "label"
        name = "Label_" + name
        parts = []
        if two_colour:
            body_name = "Plate" if params.get("mounting") in ("none", "holes") else "Plate+Mount"
            for layer, pn, fil in (("body",body_name,body_fil),("ink","Text+Border",ink_fil)):
                stl = os.path.join(td, layer + ".stl")
                v, f = ([], [])
                if run_scad(exe, scad, params, layer, stl, log):
                    v, f = read_stl(stl)
                if f: parts.append((pn, v, f, fil))
                else: log(f"[{layer}] empty (nothing to separate), skipped.")
        else:
            stl = os.path.join(td, "all.stl")
            run_scad(exe, scad, params, "all", stl, log)
            v, f = read_stl(stl)
            parts.append(("Label", v, f, body_fil))
        if not parts: raise RuntimeError("OpenSCAD produced no geometry.")
        write_3mf(out, name, parts, bed, log)

# ------------------------------------------------------------------ CLI / GUI
def coerce(kind, s):
    if kind == "bool": return str(s).lower() in ("1","true","yes","on")
    if kind == "float": return float(s)
    return str(s)

def cli(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--text", help="label_text"); ap.add_argument("--out", default="label.3mf")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="any parameter, e.g. font_size=4.5 (repeatable)")
    ap.add_argument("--openscad"); ap.add_argument("--single", action="store_true",
                    help="one part only (no body/ink split)")
    ap.add_argument("--body-filament", type=int, default=1); ap.add_argument("--ink-filament", type=int, default=2)
    ap.add_argument("--bed", default="256x256", help="bed size, e.g. 180x180")
    ap.add_argument("--dump-scad", metavar="FILE", help="write the OpenSCAD source and exit")
    a = ap.parse_args(argv)
    if a.dump_scad:
        open(a.dump_scad,"w",encoding="utf-8").write(SCAD); print("wrote", a.dump_scad); return 0
    kinds = {p[0]: p[1] for p in P}
    params = dict(PDEF)
    if a.text: params["label_text"] = a.text
    for kv in a.set:
        k, _, v = kv.partition("=")
        if k not in kinds: ap.error(f"unknown parameter {k}")
        params[k] = coerce(kinds[k], v)
    bw, bh = (float(x) for x in a.bed.lower().split("x"))
    try:
        generate(params, a.out, a.openscad, not a.single, a.body_filament, a.ink_filament, (bw,bh))
    except Exception as e:
        print("ERROR:", e, file=sys.stderr); return 1
    return 0

def gui():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    root = tk.Tk(); root.title("PrintFit Cable Label -> Bambu Studio 3MF"); root.geometry("640x780")
    vars_ = {}
    nb = ttk.Notebook(root); nb.pack(fill="x", padx=8, pady=6)
    tabs = {}
    for key, kind, dflt, tab, label, choices in P:
        if tab not in tabs:
            f = ttk.Frame(nb, padding=8); nb.add(f, text=tab); tabs[tab] = f; f.columnconfigure(1, weight=1)
        f = tabs[tab]; r = f.grid_size()[1]
        ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=2, padx=(0,10))
        if kind == "bool":
            v = tk.BooleanVar(value=dflt); ttk.Checkbutton(f, variable=v).grid(row=r, column=1, sticky="w")
        elif kind == "choice":
            v = tk.StringVar(value=dflt)
            ttk.Combobox(f, textvariable=v, values=choices, state="readonly").grid(row=r, column=1, sticky="ew")
        else:
            v = tk.StringVar(value=str(dflt)); ttk.Entry(f, textvariable=v).grid(row=r, column=1, sticky="ew")
        vars_[key] = (kind, v)

    o = ttk.LabelFrame(root, text="3MF output", padding=8); o.pack(fill="x", padx=8, pady=4); o.columnconfigure(1, weight=1)
    exe_v = tk.StringVar(value=find_openscad() or ""); out_v = tk.StringVar(value=os.path.abspath("label.3mf"))
    two_v = tk.BooleanVar(value=True); bf_v = tk.StringVar(value="1"); if_v = tk.StringVar(value="2")
    bed_v = tk.StringVar(value=list(BEDS)[0])
    def browse(var, save):
        p = filedialog.asksaveasfilename(defaultextension=".3mf", filetypes=[("3MF","*.3mf")]) if save else filedialog.askopenfilename()
        if p: var.set(p)
    ttk.Label(o, text="OpenSCAD").grid(row=0, column=0, sticky="w"); ttk.Entry(o, textvariable=exe_v).grid(row=0, column=1, sticky="ew")
    ttk.Button(o, text="...", width=3, command=lambda: browse(exe_v, False)).grid(row=0, column=2)
    ttk.Label(o, text="Save as").grid(row=1, column=0, sticky="w"); ttk.Entry(o, textvariable=out_v).grid(row=1, column=1, sticky="ew")
    ttk.Button(o, text="...", width=3, command=lambda: browse(out_v, True)).grid(row=1, column=2)
    ttk.Label(o, text="Bed").grid(row=2, column=0, sticky="w")
    ttk.Combobox(o, textvariable=bed_v, values=list(BEDS), state="readonly").grid(row=2, column=1, sticky="ew")
    ttk.Checkbutton(o, text="Two parts: plate / text+border (separate filaments)", variable=two_v).grid(row=3, column=0, columnspan=3, sticky="w")
    fr = ttk.Frame(o); fr.grid(row=4, column=0, columnspan=3, sticky="w")
    ttk.Label(fr, text="Plate filament #").pack(side="left"); ttk.Entry(fr, textvariable=bf_v, width=3).pack(side="left", padx=4)
    ttk.Label(fr, text="Text/border filament #").pack(side="left"); ttk.Entry(fr, textvariable=if_v, width=3).pack(side="left", padx=4)

    logbox = tk.Text(root, height=14, state="disabled", font=("Consolas", 9)); logbox.pack(fill="both", expand=True, padx=8, pady=4)
    q = queue.Queue()
    btn = ttk.Button(root, text="Generate 3MF")
    def pump():                      # all Tk work happens here, in the main thread
        while not q.empty():
            m = q.get()
            if m is None:
                btn.config(state="normal"); continue
            logbox.config(state="normal"); logbox.insert("end", m + "\n"); logbox.see("end"); logbox.config(state="disabled")
        root.after(100, pump)
    pump()
    def work(params, out, exe, two, bf, inf, bed):
        try:
            generate(params, out, exe, two, bf, inf, bed, q.put)
            q.put("DONE - open the .3mf in Bambu Studio.")
        except Exception as e:
            q.put("ERROR: " + str(e))
        finally:
            q.put(None)
    def go():
        try:
            params = {k: coerce(kind, v.get()) for k, (kind, v) in vars_.items()}
            bf, inf = int(bf_v.get()), int(if_v.get())
        except ValueError as e:
            messagebox.showerror("Invalid number", str(e)); return
        btn.config(state="disabled")
        threading.Thread(target=work, daemon=True, args=(
            params, out_v.get(), exe_v.get() or None, two_v.get(), bf, inf, BEDS[bed_v.get()])).start()
    btn.config(command=go); btn.pack(pady=6)
    root.mainloop()

if __name__ == "__main__":
    if len(sys.argv) > 1: sys.exit(cli(sys.argv[1:]))
    gui()
