"""Factor only the invariant bytes out of the project's two SHA-256 seed hashes."""
import hashlib
import json
import numpy as np


def row_seeds(generator, campaign, identity, packet, replicate):
    static = json.dumps([generator,campaign,identity,packet], separators=(",",":")).encode()[:-1]+b","
    first=hashlib.sha256(static)
    suffix=b","+str(replicate).encode("ascii")+b"]"
    second=hashlib.sha256((generator+"\0").encode())
    def initial_states(start,stop):
        assert 0<=start<=stop
        output=bytearray((stop-start)*16)
        for offset,i in enumerate(range(start+1,stop+1)):
            a=first.copy()
            a.update(str(i).encode("ascii")+suffix)
            b=second.copy()
            b.update(a.hexdigest().encode("ascii"))
            output[16*offset:16*offset+16]=b.digest()[:16]
        values=np.frombuffer(output,dtype="<u4").reshape((-1,4)).astype(np.int64)
        values[~values.any(axis=1),0]=1
        return values
    return initial_states
