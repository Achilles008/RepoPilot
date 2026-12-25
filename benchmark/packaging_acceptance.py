import sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))

from packaging.utils import canonicalize_names, canonicalize_name, InvalidName
assert canonicalize_names(iter(['My_Pkg','my.pkg','Z','a','MY--PKG']))==('my-pkg','z','a')
assert canonicalize_names([])==()
assert canonicalize_names(['X'])==(canonicalize_name('X'),)
try: canonicalize_names('single')
except TypeError: pass
else: raise AssertionError('bare string')
try: canonicalize_names(['valid','-invalid'],validate=True)
except InvalidName: pass
else: raise AssertionError('validation')
assert canonicalize_names(['-invalid'])==('-invalid',)
