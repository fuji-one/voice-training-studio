// Keep expected service guidance readable; never label programming errors as missing API access.
export function userErrorMessage(error){
 const message=typeof error==='string'?error:error?.message||'';
 if(/Failed to fetch|NetworkError|Load failed|fetch failed/i.test(message))return '无法连接本地服务，请检查服务是否运行及网络连接，再重试。';
 if(error instanceof TypeError||error instanceof ReferenceError||error instanceof SyntaxError||
  /Cannot read (?:properties|property)|\bis not (?:defined|a function|iterable)\b/.test(message)){
  return '页面遇到问题，请刷新后重试；若仍出现，请反馈发生前的操作。';
 }
 if(/[\u4e00-\u9fff]/.test(message))return message;
 return '服务异常，请稍后重试；若仍出现，请反馈发生前的操作。';
}
