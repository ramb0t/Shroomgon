#!/usr/bin/env python3
"""Amanita (fly agaric) PCB art. Generates Edge.Cuts outline + silkscreen art."""
import cairosvg, math, random

H=50.0; cx=26.0
cap_top_y   = 2.0
cap_half_w  = 25.0
tip_y       = 25.0     # pointed brim tip (widest)
stem_top_hw = 8.0
cap_join_y  = 30.0     # underside meets stem
neck_hw     = 8.5; neck_y=35.0
bulge_hw    = 10.0; bulge_y=44.0
foot_hw     = 7.5; foot_y=48.0
base_y      = H

def M(x,y): return f"M {cx+x:.3f} {y:.3f} "
def C(a,b,c,e,x,y): return f"C {cx+a:.3f} {b:.3f} {cx+c:.3f} {e:.3f} {cx+x:.3f} {y:.3f} "

# ---- OUTLINE (clockwise from top), stored as ordered segments ----
SEG = [
    C(13,cap_top_y, cap_half_w,tip_y-13, cap_half_w,tip_y),          # 0 dome -> right tip
    C(19,tip_y+3.5, 11,cap_join_y+0.6, stem_top_hw,cap_join_y),      # 1 underside skirt sags down
    C(neck_hw,cap_join_y+2, neck_hw,neck_y-2, neck_hw,neck_y),       # 2 neck
    C(neck_hw,neck_y+3, bulge_hw,bulge_y-4, bulge_hw,bulge_y),       # 3 bulge out
    C(bulge_hw,bulge_y+3, foot_hw,foot_y-1, foot_hw,foot_y),         # 4 tuck to foot (right)
    C(foot_hw,foot_y+2.5, 4,base_y, 0,base_y),                       # 5 round to bottom centre  [BASE]
    C(-4,base_y, -foot_hw,foot_y+2.5, -foot_hw,foot_y),              # 6 mirror up               [BASE]
    C(-foot_hw,foot_y-1, -bulge_hw,bulge_y+3, -bulge_hw,bulge_y),    # 7
    C(-bulge_hw,bulge_y-4, -neck_hw,neck_y+3, -neck_hw,neck_y),      # 8
    C(-neck_hw,neck_y-2, -neck_hw,cap_join_y+2, -stem_top_hw,cap_join_y),  # 9
    C(-11,cap_join_y+0.6, -19,tip_y+3.5, -cap_half_w,tip_y),         # 10
    C(-cap_half_w,tip_y-13, -13,cap_top_y, 0,cap_top_y),             # 11 dome (left) -> top
]
# closed path (used for silk mask + gill boundary)
d = M(0,cap_top_y) + "".join(SEG) + "Z"
# open edgecuts: drop base segs 5,6; continuous chain foot-L -> up left -> over cap -> down right -> foot-R
d_open = M(-foot_hw,foot_y) + "".join(SEG[7:12]) + "".join(SEG[0:5])

W=54.0; OX=(W-52)/2
def wrap(path,body,fill,sw,col):
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{H+2}mm" viewBox="{-OX} 0 {W} {H+2}"><path d="{path}" fill="{fill}" stroke="{col}" stroke-width="{sw}"/>{body}</svg>'
# edgecuts uses the OPEN path so the base can join existing edge cuts in KiCad
open("mushroom_edgecuts.svg","w").write(wrap(d_open,"","none","0.1","#000"))

# ---- bezier sampler for masks + gill endpoints ----
def bez(dd):
    tk=dd.replace(',',' ').split();i=0;cur=(0,0);s=[]
    while i<len(tk):
        if tk[i]=='M':cur=(float(tk[i+1]),float(tk[i+2]));i+=3
        elif tk[i]=='C':p=[cur,(float(tk[i+1]),float(tk[i+2])),(float(tk[i+3]),float(tk[i+4])),(float(tk[i+5]),float(tk[i+6]))];s.append(p);cur=p[3];i+=7
        else:i+=1
    return s
def P(p,t):m=1-t;return(m**3*p[0][0]+3*m*m*t*p[1][0]+3*m*t*t*p[2][0]+t**3*p[3][0],m**3*p[0][1]+3*m*m*t*p[1][1]+3*m*t*t*p[2][1]+t**3*p[3][1])
segs=bez(d)

# ---- SILK: spots on cap + radiating gills + stem crease ----
from PIL import Image, ImageDraw
SC=12  # px per mm
mask=Image.new("L",(int(W*SC),int((H+2)*SC)),0);md=ImageDraw.Draw(mask)
poly=[]
for sg in segs:
    for k in range(31): x,y=P(sg,k/30); poly.append(((x+OX)*SC,y*SC))
md.polygon(poly,fill=255)
px=mask.load()
def inside(xmm,ymm,r):
    ax=cx+xmm  # absolute x
    for a in range(0,360,30):
        xx=(ax+OX+r*math.cos(math.radians(a)))*SC; yy=(ymm+r*math.sin(math.radians(a)))*SC
        if not(0<=xx<mask.width and 0<=yy<mask.height and px[int(xx),int(yy)]>0): return False
    return (0<=(ax+OX)*SC<mask.width and px[int((ax+OX)*SC),int(ymm*SC)]>0)

# ---- BORDERS: offset the open edgecuts inward by a centre-line distance ----
def pin(x,y):  # point-in-polygon via mask (absolute mm)
    xx=(x+OX)*SC; yy=y*SC
    return 0<=xx<mask.width and 0<=yy<mask.height and px[int(xx),int(yy)]>0
bp=[]
for sg in bez(d_open):
    for k in range(41): bp.append(P(sg,k/40))
def offset_path(off):  # centre-line offset `off` mm inward from edgecuts
    out=[]
    for i,(x,y) in enumerate(bp):
        a=bp[max(i-1,0)]; b=bp[min(i+1,len(bp)-1)]
        tx,ty=b[0]-a[0], b[1]-a[1]; L=math.hypot(tx,ty) or 1
        nx,ny=-ty/L, tx/L                       # unit normal
        if not pin(x+nx*0.4, y+ny*0.4): nx,ny=-nx,-ny   # flip to inward side
        out.append((x+nx*off, y+ny*off))
    return "M "+" L ".join(f"{x:.2f} {y:.2f}" for x,y in out)
# copper trace: 0.6mm wide, 1mm clearance to board edge -> centre 1.0+0.3
cu_d=offset_path(1.3); CU_W=0.6
open("mushroom_border.svg","w").write(wrap(cu_d,"","none",str(CU_W),"#000"))
# silk border: 0.75mm wide, outer edge on board edge -> centre 0.375
silk_d=offset_path(0.375); SILK_W=0.75
open("mushroom_silk_border.svg","w").write(wrap(silk_d,"","none",str(SILK_W),"#000"))

random.seed(3)
spots=[]
tries=0
while len(spots)<15 and tries<12000:
    tries+=1
    r=random.uniform(1.15,3.3)
    xmm=random.uniform(-cap_half_w,cap_half_w); ymm=random.uniform(cap_top_y+2.5,22.5)
    if not inside(xmm,ymm,r+0.6): continue
    if any(math.hypot(xmm-sx,ymm-sy)<(r+sr+1.4) for sx,sy,sr in spots): continue
    spots.append((xmm,ymm,r))

silk=[]
for xmm,ymm,r in spots:
    silk.append(f'<circle cx="{cx+xmm:.2f}" cy="{ymm:.2f}" r="{r:.2f}" fill="#fff"/>')

# gills: fan from convergence to points along the brim-underside segments (segs idx 1 and 10)
conv=(cx,cap_join_y-0.3)
def seg_pts(idx,n):
    return [P(segs[idx],k/(n-1)) for k in range(n)]
under_r=seg_pts(1,11); under_l=seg_pts(10,11)
# dense boundary samples (absolute mm) for clearance checks
bnd=[]
for sg in segs:
    for k in range(61): bnd.append(P(sg,k/60))
def bdist(p):
    return min((p[0]-bx)**2+(p[1]-by)**2 for bx,by in bnd)**0.5
def inset(pt,clr):
    # nudge toward conv until clearance from boundary >= clr
    p=list(pt); moved=0.0
    while bdist(p)<clr and moved<6.0:
        dx=conv[0]-p[0]; dy=conv[1]-p[1]; L=(dx*dx+dy*dy)**0.5 or 1
        p[0]+=dx/L*0.12; p[1]+=dy/L*0.12; moved+=0.12
    return (p[0],p[1])
for e in under_r[1:-1]+under_l[1:-1]:
    ex,ey=inset(e,0.55)
    silk.append(f'<line x1="{conv[0]:.2f}" y1="{conv[1]:.2f}" x2="{ex:.2f}" y2="{ey:.2f}" stroke="#fff" stroke-width="0.5" stroke-linecap="butt"/>')
# brim rim line + stem crease (inset inside the edge)
for idx in (1,10):
    pts=[inset(P(segs[idx],k/20),0.60) for k in range(21)]
    rim="M "+" L ".join(f"{x:.2f} {y:.2f}" for x,y in pts)
    silk.append(f'<path d="{rim}" fill="none" stroke="#fff" stroke-width="0.6" stroke-linecap="butt"/>')
# stem: 12 lines running cap -> base, converging to the centre; thick/thin split to two exports
prof=[]  # right-side profile as centred half-width vs y: top (cap join) -> bottom (base centre)
for i in (2,3,4,5):
    for k in range(30): x,y=P(segs[i],k/29); prof.append((x-cx,y))
EDGE_IN=2.5                              # outermost line sits this far inside the stem edge
fracs=[1.0,0.82,0.64,0.46,0.28,0.1]      # 6 levels per side, outer -> inner
thick=[]; thin=[]
for side in (-1,1):
    for idx,f in enumerate(fracs):
        pth="M "+" L ".join(f"{cx+side*f*max(hw-EDGE_IN,0):.2f} {y:.2f}" for hw,y in prof)
        (thick if idx%2==0 else thin).append(pth)   # outer line thick, then alternate
STEM_TW=0.35; STEM_NW=0.2
def stem_svg(paths,sw):
    body="".join(f'<path d="{p}" fill="none" stroke="#000" stroke-width="{sw}"/>' for p in paths)
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{H+2}mm" viewBox="{-OX} 0 {W} {H+2}">{body}</svg>'
open("mushroom_stem_thick.svg","w").write(stem_svg(thick,STEM_TW))
open("mushroom_stem_thin.svg","w").write(stem_svg(thin,STEM_NW))

silk_svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{H+2}mm" viewBox="{-OX} 0 {W} {H+2}">{"".join(silk)}</svg>'
open("mushroom_silk.svg","w").write(silk_svg)

# ---- GILL REGION (F.Mask): thin lens/almond straddling the brim-tip line ----
gill_d  = M(cap_half_w,tip_y)                                            # right tip
gill_d += C(cap_half_w*0.5,tip_y-7, -cap_half_w*0.5,tip_y-7, -cap_half_w,tip_y)  # dome-side arc (bulge up)
gill_d += C(-cap_half_w*0.5,tip_y+7, cap_half_w*0.5,tip_y+7, cap_half_w,tip_y)   # stem-side arc (bulge down)
gill_d += "Z"
open("mushroom_gills_mask.svg","w").write(wrap(gill_d,"","#000","0","#000"))

# ---- realistic preview: black board + white silk ----
prev=f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{H+2}mm" viewBox="{-OX} 0 {W} {H+2}"><path d="{d}" fill="#111" stroke="none"/><path d="{gill_d}" fill="#c86432" fill-opacity="0.55" stroke="none"/><path d="{silk_d}" fill="none" stroke="#fff" stroke-width="{SILK_W}"/><path d="{cu_d}" fill="none" stroke="#e0a030" stroke-width="{CU_W}"/>{"".join(silk)}{"".join(f'<path d=\'{p}\' fill=\'none\' stroke=\'#fff\' stroke-width=\'{STEM_TW}\'/>' for p in thick)}{"".join(f'<path d=\'{p}\' fill=\'none\' stroke=\'#fff\' stroke-width=\'{STEM_NW}\'/>' for p in thin)}</svg>'
cairosvg.svg2png(bytestring=prev.encode(), write_to="mushroom_preview.png", output_width=460)
print("spots",len(spots))
