"""Check publishable source files only. Report locations/categories, never matched secrets."""
import os
import re
import subprocess
from pathlib import Path

RULES={
    'personal_directory':re.compile(r'(?:[A-Za-z]:[\\/](?:Users|Documents and Settings)[\\/][^\s<>]+|/(?:Users|home)/(?!runner/|user/)[^\s/<>]+/)'),
    'private_instance':re.compile(r'connect\.[A-Za-z0-9-]+\.seetacloud\.com',re.I),
    'private_ip':re.compile(r'(?<!\d)(?:192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(?!\d)'),
    'private_key':re.compile(r'-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----'),
    'api_secret':re.compile(r'(?<![\w-])sk-[A-Za-z0-9_-]{24,}'),
    'github_secret':re.compile(r'(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,})'),
}
PRIVATE_SUFFIXES={'.wav','.m4a','.mp3','.flac','.webm','.ogg','.safetensors','.pth','.pt','.pem','.key','.db','.sqlite','.sqlite3','.zip','.log','.pyc'}
PRIVATE_SUFFIXES.update({'.opus','.aac','.aiff','.wma','.caf','.mp4','.mov','.ckpt','.bin','.onnx','.npz','.npy','.pkl','.pickle','.p12','.pfx'})
PRIVATE_PARTS={'.studio','.venv','.validation','__pycache__'}


def findings(path,relative):
    relative=Path(relative);issues=[]
    if relative.suffix.lower() in PRIVATE_SUFFIXES or PRIVATE_PARTS.intersection(relative.parts) or relative.name.startswith('.env') and relative.name!='.env.example':
        issues.append((relative.as_posix(),0,'runtime_or_private_file'))
    try:lines=Path(path).read_text(encoding='utf-8').splitlines()
    except UnicodeError:return issues
    for number,line in enumerate(lines,1):
        for kind,pattern in RULES.items():
            if pattern.search(line):issues.append((relative.as_posix(),number,kind))
    return issues


def source_files(root):
    root=Path(root)
    if not (root/'.git').exists():
        # Source archives are usable without Git or the developer's runtime folders.
        names=[]
        excluded=PRIVATE_PARTS|{'.git','.pytest_cache','node_modules'}
        for directory,folders,files in os.walk(root):
            folders[:]=[name for name in folders if name not in excluded]
            names.extend((Path(directory)/name).relative_to(root).as_posix() for name in files)
        return sorted(names)
    names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','-z'],cwd=root).decode('utf-8').split('\0')
    return sorted({name for name in names if name and (root/name).is_file()})


def main():
    root=Path(__file__).resolve().parents[1];names=source_files(root);issues=[]
    for name in names:issues.extend(findings(root/name,name))
    for name,line,kind in issues:print(f'{kind}: {name}:{line}')
    if issues:return 1
    print(f'Source hygiene passed ({len(names)} publishable files; runtime data excluded).');return 0


if __name__=='__main__':raise SystemExit(main())
