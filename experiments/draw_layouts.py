"""Draw the manuscript's two layout figures from frozen geometry. No dispatch or simulation."""
from pathlib import Path
import gzip,json,math,sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.collections import LineCollection
from matplotlib import patheffects as pe
ROOT=Path(__file__).resolve().parent
S=ROOT/'source';OUT=ROOT/'draft/figures'
sys.path.insert(0,str(S))
from geo_scene import build_geo_scene
plt.rcParams.update({'font.sans-serif':['Microsoft YaHei','DejaVu Sans'],'pdf.fonttype':42,'axes.unicode_minus':False})
LABELS={'S1':'分散—均匀','S2':'分散—内圈集中','S3':'集中—均匀','S4':'集中—内圈集中'}
def markers():
 return [Line2D([],[],ls='',marker=m,ms=5,color=c,label=label)
         for m,c,label in [('s','#8f3432','仓库'),('o','#397e90','卸货点'),('D','#534a78','充电站')]]
def draw_nodes(ax,pts,small):
 ax.scatter(*pts[4:].T,s=17 if small else 13,c='#397e90',zorder=3)
 ax.scatter(*pts[:3].T,s=50 if small else 40,c='#8f3432',marker='s',edgecolor='white',lw=.6,zorder=4)
 ax.scatter(*pts[3],s=35 if small else 27,c='#534a78',marker='D',zorder=4)
 for i in range(3):
  ax.annotate(f'{i+1}号仓',pts[i],xytext=((5,4) if not small else ((6,-3) if i<2 else (-28,4))),textcoords='offset points',
   fontsize=7.7 if not small else 8.2,color='#672421',zorder=5,path_effects=[pe.withStroke(linewidth=2,foreground='white')])
def synth():
 fig,axes=plt.subplots(1,2,figsize=(6.4,3.46))
 for ax,m,title in zip(axes,['spread','clustered'],['(a) 仓库分散','(b) 仓库集中']):
  xyz=build_geo_scene(0,load_mode=m,spread='uniform',unload_resolution='point')['_geo']['node_coords']
  pts=np.asarray(xyz)
  ax.add_patch(plt.Circle((0,0),15,facecolor='white',edgecolor='#9AAFB5',lw=.9))
  draw_nodes(ax,pts,True)
  ax.set(xlim=(-16.4,16.4),ylim=(-16.4,16.4),aspect='equal',xticks=[-15,0,15],yticks=[-15,0,15])
  ax.set_title(title,fontsize=11,pad=6)
  ax.set_xlabel('x（公里）',fontsize=9.5,labelpad=1)
  ax.tick_params(labelsize=9,direction='out',length=2,pad=1)
  for spine in ax.spines.values():spine.set_color('#a6b8bb')
 axes[0].set_ylabel('y（公里）',fontsize=9.5,labelpad=1)
 fig.subplots_adjust(left=.085,right=.985,top=.81,bottom=.145,wspace=.18)
 fig.legend(handles=markers(),loc='upper center',ncol=3,frameon=False,fontsize=10,borderaxespad=0.1)
 fig.savefig(OUT/'fig_scene.pdf');plt.close(fig)
def road():
 spec=json.loads((S/'scenarios.json').read_text(encoding='utf8'))
 with gzip.open(ROOT/'cartography/road_snapshot.json.gz','rt',encoding='utf8') as f:network=json.load(f)
 center=network['center']; lonlat=np.asarray(list(network['nodes'].values()),dtype=float)
 P=np.radians(lonlat-center)*6371.009*[math.cos(math.radians(center[1])),1.]
 xy=dict(zip(map(int,network['nodes']),P.tolist()))
 roads=[[xy[n] for n in ids] for _,kind,_,ids in network['ways'] if kind.startswith(('primary','secondary','tertiary'))]
 fig,axes=plt.subplots(2,2,figsize=(7,6.7))
 for ax,(name,sc) in zip(axes.flat,spec['scenes'].items()):
  ax.add_collection(LineCollection(roads,colors='#c2c9c8',lw=.3,zorder=1))
  draw_nodes(ax,np.asarray(sc['xy']),False)
  ax.add_patch(plt.Circle((0,0),9,fill=False,ls='--',lw=.6,color='#969aa0',zorder=2))
  ax.plot([-14,-9],[-13.5,-13.5],lw=1,color='#333333');ax.text(-11.5,-12.7,'5 km',ha='center',fontsize=7)
  ax.set(xlim=(-15.6,15.6),ylim=(-15.6,15.6),aspect='equal',xticks=[],yticks=[])
  ax.set_title(name+' '+LABELS[name],fontsize=10,pad=5)
  for spine in ax.spines.values():spine.set_color('#b5baba')
 h=markers()+[Line2D([],[],ls='--',lw=.6,color='#969aa0',label='9 公里内圈边界')]
 fig.legend(handles=h,loc='lower center',ncol=4,frameon=False,fontsize=8.5)
 fig.subplots_adjust(left=.035,right=.965,top=.955,bottom=.06,wspace=.13,hspace=.16)
 for ext in ('pdf','png'):fig.savefig(OUT/('fig_suzhou_four_scenes.'+ext),dpi=180)
 plt.close(fig)
if __name__=='__main__':synth();road()
