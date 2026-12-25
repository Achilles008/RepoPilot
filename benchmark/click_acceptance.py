import sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))

import click
from click.testing import CliRunner
p=click.DelimitedList(int, separator=':')
assert p.convert(' 4 : -2 ',None,None)==(4,-2)
assert p.convert('',None,None)==()
assert p.convert(None,None,None) is None
assert p.convert(['7',8],None,None)==(7,8)
try: click.DelimitedList(separator='')
except ValueError: pass
else: raise AssertionError('empty separator')
@click.command()
@click.option('--items',type=p)
def cli(items): click.echo(repr(items))
r=CliRunner()
assert r.invoke(cli,['--items','3:4']).output.strip()=='(3, 4)'
assert r.invoke(cli,['--items','3::4']).exit_code==2
assert r.invoke(cli,['--items','3:x']).exit_code==2
