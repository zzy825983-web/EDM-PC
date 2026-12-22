"""重放主文车辆及事件，核对既有每日记录。车辆号按论文从 1 起记。"""
from run import HOME,config,AuditSim,read,save,run_one,FIELDS,np,sys

def replay(folder,scene,seed):
    row,events=run_one('road',scene,seed,'base','E',True)
    source=next(x for x in read(folder/'daily.json')['rows'] if (x['metric'],x['scene'],x['seed'],x['variant'],x['policy'])==('road',scene,seed,'base','E'))
    assert row['pair_hash']==source['pair_hash'] and all(abs(row[k]-source[k])<1.e-7 for k in FIELDS)
    assert row['proactive_charges']==source['proactive_charges']
    sim=AuditSim(config('road',scene,seed,'base'),10,1,seed)
    for ev in row['proactive_charges']:
        i=ev['node'];routes=[]
        for j in range(3):
            q,b,approach,loaded,reserve=min((sim.energy*(sim.D[i,j]+sim.D[j,b])+max(sim.reserve,sim.energy*sim.D[b,sim.charge_zone]),
                int(b),sim.energy*sim.D[i,j],sim.energy*sim.D[j,b],max(sim.reserve,sim.energy*sim.D[b,sim.charge_zone]))
                for b in np.flatnonzero(sim.od[j]))
            routes.append(dict(depot=j+1,node=b,threshold=q,approach=approach,delivery=loaded,reserve=reserve))
        assert abs(min(a['threshold'] for a in routes)-ev['threshold'])<1.e-7
        ev.update(routes=routes,back_energy=sim.energy*ev['km'])
    save(folder/f'trace_{scene}_{seed}.json',dict(scene=scene,seed=seed,events=events,returns=row['proactive_charges'],pair_hash=row['pair_hash']))

if __name__=='__main__':
    for scene in ['S1','S3']:replay(HOME/(sys.argv[1] if len(sys.argv)>1 else 'outputs'),scene,40)
