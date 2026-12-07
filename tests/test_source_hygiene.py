from scripts.check_source_hygiene import findings,source_files


def test_hygiene_reports_locations_without_echoing_sensitive_content(tmp_path):
    path=tmp_path/'bad.py';secret='sk-'+('x'*30)
    path.write_text('key='+secret+'\npath='+('C:'+'\\Users\\')+'someone\\audio\n',encoding='utf-8')
    result=findings(path,'bad.py')
    assert {row[2] for row in result}=={'api_secret','personal_directory'}
    assert secret not in repr(result) and 'someone' not in repr(result)
    assert findings(path,'.studio/data.sqlite3')[0][2]=='runtime_or_private_file'


def test_generic_relative_paths_and_placeholder_hostnames_are_portable(tmp_path):
    path=tmp_path/'safe.py';path.write_text("root = Path(data_dir)\nhost='example.invalid'\n",encoding='utf-8')
    assert findings(path,'safe.py')==[]


def test_source_archive_can_be_checked_without_git_or_runtime_data(tmp_path):
    (tmp_path/'app.py').write_text('print("example")',encoding='utf-8')
    (tmp_path/'.env').write_text('SYNTHETIC=value',encoding='utf-8')
    for name in ['.studio','.venv','.validation','__pycache__']:
        folder=tmp_path/name;folder.mkdir();(folder/'private.txt').write_text('excluded',encoding='utf-8')
    assert source_files(tmp_path)==['.env','app.py']
    assert findings(tmp_path/'.env','.env')[0][2]=='runtime_or_private_file'


def test_github_credentials_and_additional_private_formats_are_rejected(tmp_path):
    path=tmp_path/'synthetic.txt'
    for prefix in ['gh'+'p_','github_'+'pat_']:
        path.write_text(prefix+'x'*40,encoding='utf-8')
        assert findings(path,'config.py')==[('config.py',1,'github_secret')]
    path.write_text('synthetic placeholder',encoding='utf-8')
    for suffix in ['.flac','.webm','.ckpt','.bin','.onnx','.p12']:
        assert findings(path,'private'+suffix)[0][2]=='runtime_or_private_file'
