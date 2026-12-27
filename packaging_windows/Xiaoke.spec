from pathlib import Path

root = Path(SPECPATH).parent
analysis = Analysis([str(root / 'packaging_windows' / 'entry.py')], pathex=[str(root)],
                    excludes=['pytest', 'matplotlib', 'numpy', 'IPython', 'pip'])
pyz = PYZ(analysis.pure)

def program(name, console):
    return EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name,
               icon=str(root / 'art' / 'xiaoke.ico'), console=console,
               contents_directory='.', upx=False)

gui = program('Xiaoke', False)
helper = program('XiaokeAgent', True)
dist = COLLECT(gui, helper, analysis.binaries, analysis.datas, name='Xiaoke', upx=False)
