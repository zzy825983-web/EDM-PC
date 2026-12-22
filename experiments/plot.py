"""Draw the two paired contrasts against the nearest-depot policy as vector artwork."""
import json,sys
from pathlib import Path
home=Path(__file__).resolve().parent
out=home/(sys.argv[1] if len(sys.argv)>1 else 'outputs')
summary=json.loads((out/('summary.json' if (out/'summary.json').exists() else 'interim.json')).read_text(encoding='utf8'))['base']
lines=[r'''\begingroup
\begin{tikzpicture}[x=1cm,y=1cm,font=\sffamily\fontsize{8.5}{10}\selectfont]
\node[anchor=west,font=\heiti\small] at (0,5.23) {布局};
\draw[black,line width=.35pt] (0,4.94)--(16.55,4.94);
\draw[black,line width=.35pt] (0,2.60)--(16.55,2.60);
''']
rows=[(m,'S'+str(i)) for m in ('synthetic','road') for i in range(1,5)]
for idx,(m,s) in enumerate(rows):
    y=4.55-idx*.54-(.13 if idx>3 else 0)
    label=('合成' if m=='synthetic' else '苏州道路')+' '+s
    lines.append(r'\node[anchor=west] at (0,%.3f) {%s};'%(y,label))
for f,heading,start,end,left,right,ticks in [('profit','日利润差（元/天）',2.05,7.5,-60,380,[-50,0,100,200,300]),
      ('satisfaction','订单满足率差（百分点）',9.58,15.03,-4,22,[-4,0,5,10,15,20])]:
    bounds=[summary[m][s]['E-B'][f] for m,s in rows]
    import math
    step=100 if f=='profit' else 5
    left=min(-step, math.floor(min(z['lower'] for z in bounds)/step)*step)
    right=math.ceil(max(z['upper'] for z in bounds)/step)*step
    ticks=range(left,right+1,step)
    def x(n):return start+(end-start)*(n-left)/(right-left)
    lines.append(r'\node[font=\heiti\small] at (%.3f,5.23) {%s};'%((start+end)/2,heading))
    for num in ticks:
        style='black,line width=.6pt' if num==0 else 'black,dash pattern=on .35pt off 3.5pt,line width=.3pt'
        lines.append(r'\draw[%s] (%.3f,.42)--(%.3f,4.92);'%(style,x(num),x(num)))
        lines.append(r'\node[anchor=north] at (%.3f,.40) {$%s$};'%(x(num),num))
    for idx,(m,s) in enumerate(rows):
        val=summary[m][s]['E-B'][f]
        y=4.55-idx*.54-(.13 if idx>3 else 0)
        color='black'
        a,b,c=[x(val[k]) for k in ['lower','mean','upper']]
        assert a>=start and c<=end
        lines.append(r'\draw[%s,line width=.85pt] (%.3f,%.3f)--(%.3f,%.3f);'%(color,a,y,c,y))
        for z in (a,c):
            lines.append(r'\draw[%s,line width=.65pt] (%.3f,%.3f)--(%.3f,%.3f);'%(color,z,y-.08,z,y+.08))
        lines.append(r'\fill[%s] (%.3f,%.3f) circle (1.65pt);'%(color,b,y))
        lines.append(r'\node[anchor=east,text=%s] at (%.3f,%.3f) {$%+.2f$};'%(color,end+1.45,y,val['mean']))
lines+=['\\end{tikzpicture}','\\endgroup']
(home/'draft/figures/fig_nearest_pairs.tex').write_text('\n'.join(lines)+'\n',encoding='utf8')

if (home.parent/'code/paper_pipeline.py').is_file() and (home.parent/'figures').is_dir():
    (home.parent/'figures/fig_nearest_pairs.tex').write_bytes((home/'draft/figures/fig_nearest_pairs.tex').read_bytes())
