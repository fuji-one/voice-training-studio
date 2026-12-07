export function modelPlanHtml(plan,E){
 if(!plan)return '';
 const r=plan.recording,env=plan.environment,cap=plan.capabilities;
 return `<p><span class="badge">配置方案已生成</span> 录音稿、数据格式和配套环境按${E(plan.model_name)}安排。</p>
 <details class="model-plan"><summary>查看系统安排的录音与环境方案</summary>
 <p>起步录音规划：约${Math.round(r.target_seconds/60)}分钟，每段约${r.segment_seconds}秒、${r.recommended_characters[0]}—${r.recommended_characters[1]}字。保留完整语境，实际时长以录音为准。</p>
 <p>训练副本：${r.training_sample_rate} Hz · ${E(plan.data.label)}。原录音保留，校对副本单独使用。</p>
 <p>数据处理：${E(plan.data.stages.join(' → '))}</p>
 <p>环境参考：Python ${E(env.python)} · PyTorch ${E(env.torch)} · CUDA ${E(env.cuda)}</p>
 <p>配套组件：${E(env.dependencies.join('、'))}</p>
 <p>本机：${E(plan.environments.local.recommendation)}。AutoDL：${E(plan.environments.autodl.recommendation)}。</p>
 <p>环境按模型隔离，先检查${E(plan.checks.join('、'))}，再开始正式训练。</p>
 <p>${cap.auto_install?'已提供环境准备入口，安装后仍需实际检查。':'本模型自动安装尚未接入，当前提供配置方案。'}${cap.auto_train?'同一基座和数据独立训练三次，最后试听选择。':'本模型自动训练尚未接入。'}</p>
 <p class="small">参考组合尚未代表本次环境已检查通过。</p>
 <div class="row">${plan.sources.map((url,index)=>`<a href="${E(url)}" target="_blank" rel="noopener">官方依据${index+1}</a>`).join('')}</div></details>`;
}
