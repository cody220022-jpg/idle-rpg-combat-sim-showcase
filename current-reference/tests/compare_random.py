import random,json,hashlib,pathlib,sys,os
from idle_hero_sim import packet_runner as p,fast_packet_runner as f,fast_opcode_core as o,fast_numba_core as n
from idle_hero_sim.binary_unit_metrics import coerce_battle_row_types
rand=random.Random(12345)
digest=hashlib.sha256()
for size in range(1,6):
 teams=p.legal_teams(size);count=len(teams);packet=f'{size}v{size}'
 for k in range(200):
  di=rand.randrange(count);ai=rand.randrange(count);d=teams[di];a=teams[ai];i=di*count+ai+1
  rows=[p.battle_row(packet,i,d,a,'comparison'),f.battle_row(packet,i,d,a,'comparison'),o.opcode_battle_row(packet,i,o.compile_team(d),o.compile_team(a),'comparison',500),n.numba_battle_row(packet,i,d,a,'comparison',500)]
  rows=[coerce_battle_row_types(dict(row)) for row in rows]
  for other in rows[1:]:
   if other!=rows[0]:
    diff=[key for key in rows[0] if rows[0].get(key)!=other.get(key)]
    raise AssertionError((packet,i,d.modules_label,a.modules_label,diff))
  digest.update(json.dumps(rows[0],sort_keys=True,separators=(',',':')).encode()+b'\n')
 print(packet,200,'all four paths exact')
print('1000 randomized canonical rows SHA256',digest.hexdigest())

assert digest.hexdigest() == 'b4487568dfe4303e6c0d513b37e39f29beabbf2afe29b75d3d704c7971fcf236', 'Accepted neutral reference digest differs'
