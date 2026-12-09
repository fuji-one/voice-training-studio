export function mediaPlaying(root=globalThis.document){
 return Array.from(root?.querySelectorAll?.('audio,video')||[]).some(media=>media.paused===false&&!media.ended);
}
export const playbackMessage='录音正在播放，请先暂停或等待播放结束，再开始录音或重录。';
