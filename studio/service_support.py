"""Explicit provider adapters, not guesses based on model names or marketing labels."""
def audio_support(profile):
    if (profile.get('base_url')=='https://ark.cn-beijing.volces.com/api/v3' and
            profile.get('model')=='doubao-seed-2-1-lite-260915'):
        return dict(automatic=True,name='豆包',protocol='chat_audio',
            message='采用第一段录音时自动验证录音核对能力。')
    return dict(automatic=False,name='',protocol=None,
        message='该地址或型号暂未自动适配音频；仍可生成稿件，也可在高级设置连接独立音频服务。')
