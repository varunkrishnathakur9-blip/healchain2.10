import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
from config.curve import G
from crypto.ec_utils import point_mul
from crypto.bsgs import recover_vector, _BSGS_CTX_BY_BOUND, _BASE_FULL_ABS_BOUND, _tier_abs_bounds
from config.limits import QUANTIZATION_SCALE
from aggregation.aggregator import _validate_aggregation_weights, _normalize_aggregate_update

phase=sys.argv[1] if len(sys.argv)>1 else "vectors"
pt=lambda v: None if v==0 else point_mul(G,v)
cases={
 "positive":[1,2,9], "negative":[-1,-2,-9], "mixed_zero":[0,3,-4,0],
 "repeated":[7,7,-7,7], "sparse_recovered":[-5,0,0,12,0,-1],
 "different_magnitudes":[1,-100,10000,-9999],
}
if phase=="vectors":
 for name,values in cases.items():
  print("start",name,flush=True)
  points=[pt(v) for v in values]
  t=time.perf_counter(); got=recover_vector(points,weight_sum=1); elapsed=time.perf_counter()-t
  print(json.dumps({"case":name,"expected":values,"actual":got,"match":values==got,"sec":round(elapsed,4)}),flush=True)
 # Repeated call/input changes exercise local point cache and shared bound context.
 original=[pt(v) for v in cases["mixed_zero"]]
 for label,pts in [("first",original),("same_again",original),("different",[pt(v) for v in [2,0,-3]]),("original_again",original),("different_dimension",[pt(v) for v in [8,-8]])]:
  t=time.perf_counter(); got=recover_vector(pts,weight_sum=1); print("cache",label,got,"sec",round(time.perf_counter()-t,4),flush=True)
 print("context_bounds_cached",sorted(_BSGS_CTX_BY_BOUND),flush=True)
 print("configured_base",_BASE_FULL_ABS_BOUND,"tiers_for_weight_1",_tier_abs_bounds(_BASE_FULL_ABS_BOUND),flush=True)
elif phase=="weighted-boundary":
 weights=[2,0]; normalized=_validate_aggregation_weights(weights,2); bound=_BASE_FULL_ABS_BOUND*sum(normalized)
 print("weights",normalized,"effective_bound",bound,flush=True)
 for value in [bound,-bound,bound+1,-bound-1]:
  print("start",value,flush=True); t=time.perf_counter()
  try:
   got=recover_vector([point_mul(G,value)],weight_sum=sum(normalized))
   print("result",value,got[0],got[0]==value,"sec",round(time.perf_counter()-t,2),flush=True)
  except Exception as e: print("rejected",value,type(e).__name__,str(e),"sec",round(time.perf_counter()-t,2),flush=True)
elif phase=="normalization":
 vectors=[[2,-1,0],[4,3,0],[-3,2,0]]; weights=[2,3,1]
 q=[sum(weights[i]*vectors[i][j] for i in range(len(weights))) for j in range(3)]
 raw=recover_vector([pt(v) for v in q],weight_sum=sum(weights))
 dequant=[v/QUANTIZATION_SCALE for v in raw]
 actual=_normalize_aggregate_update(dequant,normalization_factor=sum(weights))
 expected=[v/(QUANTIZATION_SCALE*sum(weights)) for v in q]
 print(json.dumps({"weights":weights,"oracle_q":q,"raw_recovered":raw,"scale":QUANTIZATION_SCALE,"actual":actual,"expected":expected,"match":actual==expected},sort_keys=True))
else: raise SystemExit("phase: vectors | weighted-boundary | normalization")
