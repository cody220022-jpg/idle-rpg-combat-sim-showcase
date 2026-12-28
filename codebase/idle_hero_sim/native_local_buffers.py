"""Fixed non-escaping temporaries. Used only in the helper frame owning the storage."""
from llvmlite import ir
from numba import types
from numba.core import cgutils
from numba.extending import intrinsic
from numba.np.arrayobj import populate_array


def make_local(dtype,size):
    arr_type=types.Array(dtype,1,"C")
    @intrinsic
    def local(typingctx):
        def codegen(context,builder,sig,args):
            elem=context.get_value_type(dtype)
            array_type=ir.ArrayType(elem,size)
            storage=cgutils.alloca_once(builder,array_type)
            builder.store(cgutils.get_null_value(array_type),storage)
            ptr=builder.bitcast(storage,elem.as_pointer())
            array=context.make_array(arr_type)(context,builder)
            shape=context.get_constant(types.intp,size)
            item=context.get_constant(types.intp,8)
            populate_array(array,data=ptr,shape=[shape],strides=[item],itemsize=item,meminfo=None)
            return array._getvalue()
        return arr_type(),codegen
    return local


local_int10=make_local(types.int64,10)
local_int64=make_local(types.int64,64)
local_float10=make_local(types.float64,10)
