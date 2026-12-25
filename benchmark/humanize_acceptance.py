import sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))

from decimal import Decimal
import humanize
assert humanize.naturalrange(1000,2500)=='1,000–2,500'
assert humanize.naturalrange(2500,-1000,separator=' to ')=='2,500 to -1,000'
assert humanize.naturalrange(3,Decimal('3.00'))=='3'
assert humanize.naturalrange(Decimal('1.50'),Decimal('2.75'))==humanize.intcomma(Decimal('1.50'))+'–'+humanize.intcomma(Decimal('2.75'))
assert humanize.naturalrange(1,2,separator='')=='12'
assert humanize.intcomma(12345)=='12,345'
