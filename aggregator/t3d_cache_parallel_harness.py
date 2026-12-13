import json, os, sys, time, tracemalloc
os.environ.setdefault("BSGS_WORKERS","2")
os.environ.setdefault("BSGS_CHUNK_SIZE","2")
sys.path.insert(0,os.path.join(os.path.dirname(__file__),"src"))
from config.curve import G
from crypto.ec_utils import point_mul
from crypto.bsgs import _get_bsgs_ctx,_BSGS_CTX_BY_BOUND,recover_vector

def main():
    phase=sys.argv[1]
    if phase=="memory":
        tracemalloc.start(); rows=[]
        for bound in [10_000,1_000_000,100_000_000]:
            before,_=tracemalloc.get_traced_memory(); ctx=_get_bsgs_ctx(bound); after,peak=tracemalloc.get_traced_memory()
            rows.append({"abs_bound":bound,"m":ctx.m,"baby_entries":len(ctx.baby_steps),"incremental_traced_bytes":after-before,"total_current_bytes":after,"peak_bytes":peak,"cache_contexts":len(_BSGS_CTX_BY_BOUND)})
            print(json.dumps(rows[-1]),flush=True)
        print("retained_context_keys",sorted(_BSGS_CTX_BY_BOUND),flush=True)
    elif phase=="parallel":
        values=[5,-7,0,13,-2,5]
        points=[None if v==0 else point_mul(G,v) for v in values]
        start=time.perf_counter(); got=recover_vector(points,weight_sum=1); elapsed=time.perf_counter()-start
        print(json.dumps({"workers":2,"chunk_size":2,"expected":values,"actual":got,"match":values==got,"sec":round(elapsed,4)}),flush=True)
    else: raise SystemExit("phase memory|parallel")

if __name__=="__main__": main()
