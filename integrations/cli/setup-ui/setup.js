// The QuoteMem setup page (served by `quotemem setup --ui` on 127.0.0.1).
// The one-time code arrives in the URL's fragment; it is taken out of the
// address bar at once and traded for the page's session code, which every
// later request sends as a header. Keys typed here go only to this
// computer's setup server.
'use strict';

const TEXT = {
  en: {
    title: 'setup',
    intro: 'QuoteMem gives your AI apps a long-term memory that stays on this computer. Choose the models, connect your apps, and save.',
    models: 'Models',
    embeddingSource: 'Embeddings for memory search',
    remoteEmbedding: 'Use the provider configured above',
    localInfo: 'Selecting a local model downloads the engine and weights from Haidass_rs on GitHub. Chat still uses your provider. Youtu is not intended for use within the EU.',
    downloading: 'Downloading and verifying {model}…',
    readyLocal: 'Ready for local search. Future starts use the cached files.',
    downloadFailed: 'Download failed. Check GitHub access, runtime and disk space, then retry.',
    rebuild: 'This store uses another model. Run quotemem rebuild into a new directory first.',
    presetLocal: 'Fast (recommended) · DeepSeek V4.1 Flash with thinking off and local embeddings',
    presetFast: 'Fast (recommended): DeepSeek V4.1 Flash with thinking off, Qwen3.7 embeddings. Saves memories in seconds.',
    presetDefault: 'Careful: the same models with thinking on. Slower and costs more.',
    presetCustom: 'Custom: your own OpenAI-compatible endpoints',
    key: 'Alibaba Cloud Model Studio (Bailian) API key',
    keySaved: 'A key is saved. Leave this empty to keep it.',
    keyWhere: 'Get a key (China region) at',
    chatUrl: 'Chat model base URL', chatModel: 'Chat model name', chatKey: 'Chat API key',
    structured: 'Structured output', reasoning: 'Thinking',
    reasoningDefault: 'the provider\'s default', reasoningOff: 'off', reasoningHigh: 'high',
    embedUrl: 'Embedding base URL (empty: the chat URL)', embedModel: 'Embedding model name', embedKey: 'Embedding API key (empty: the chat key)',
    review: 'Review of new memories',
    reviewStandard: 'standard (recommended): the model checks memories that may update stored ones',
    reviewFast: 'fast: local rules only',
    reviewFull: 'full: the model checks every new memory',
    reviewFixed: 'Your memory store already exists, so its review stays as it is.',
    check: 'Check key', checking: 'Checking (one call to each model)...',
    checkOk: 'Key works.',
    checkKey: 'The key was refused. Use a Model Studio key from the China region, not a DeepSeek key.',
    checkArrears: 'The Alibaba Cloud account is overdue. Top it up, then check again.',
    checkRate: 'The provider is rate limiting or out of quota. Try again later.',
    checkConfig: 'These settings were refused.',
    checkRuntime: 'The check could not run.',
    checkOther: 'The check failed.',
    apps: 'Connect your apps',
    appsHint: 'Ticked apps get a "quotemem" entry in their MCP settings (the file is shown). Untick an app to take QuoteMem out of it again.',
    noApps: 'No supported app was found on this computer (WorkBuddy, Claude Desktop, Cherry Studio, Cursor). Install and open one once, then open this page again from QuoteMem.',
    connected: 'connected', replaces: 'its own "quotemem" entry is replaced (a backup is kept); tick it to replace',
    missingWorkBuddy: 'WorkBuddy was not found here. If you use it, open it once, then open this page again from QuoteMem (QuoteMem Settings) and tick it. Or add this entry yourself in WorkBuddy: Settings > MCP > Add, then click Trust.',
    rule: 'Let WorkBuddy use memory on its own (adds a rule file: {file})',
    ruleOther: '{file} exists and is not QuoteMem\'s; it is kept.',
    paste: 'Add this entry yourself: Settings > MCP Servers > Add Server > Import from JSON.',
    problem: 'This file cannot be changed safely: {problem}. Add this entry yourself:',
    copy: 'Copy', copied: 'Copied',
    autostart: 'Start at sign-in',
    autostartLabel: 'Start QuoteMem when I sign in to this computer',
    autostartOther: 'The current entry starts QuoteMem from another folder: {target}. Saving points it here.',
    save: 'Save and start', saving: 'Saving and starting the memory service...',
    close: 'Close without saving',
    closed: 'You can close this window.',
    fix: 'Please fix the fields marked in red.',
    missing: 'needed', invalid: 'not valid', url: 'an https URL without a user name or password', fixed: 'cannot change for an existing store',
    saved: 'Settings saved to {file}.',
    appConnected: '{name}: connected.', appRemoved: '{name}: QuoteMem taken out.', appFailed: '{name}: not changed. {detail}',
    nextWorkBuddy: 'In WorkBuddy: open Settings > MCP, click Trust for quotemem, then restart WorkBuddy.',
    nextClaude: 'Quit Claude Desktop fully (also from the tray) and start it again.',
    nextCursor: 'Restart Cursor.',
    running: 'The memory service is running.',
    notRunning: 'The memory service did not start: {detail}',
    opening: 'Opening the memory console...',
    openFailed: 'The console did not open: {detail}',
    done: 'Done. QuoteMem is running; you can close this window.',
    error: 'Something went wrong: {detail}',
    transient: 'QuoteMem is running from a temporary copy (inside the zip file, or from the disk image). Unzip the whole folder first (on a Mac: drag QuoteMem to Applications), then open QuoteMem from there.',
    uninstall: 'Uninstall',
    uninstallHint: 'Remove QuoteMem from this computer. Your memories and settings are kept.',
    uninstallHintWindows: 'This opens Uninstall QuoteMem, which asks first.',
    uninstallButton: 'Uninstall QuoteMem…',
    uninstallConfirm: 'This turns off the start at sign-in, takes QuoteMem out of the apps it connected (WorkBuddy, Claude Desktop, Cursor, and WorkBuddy\'s rule file), stops the memory service and moves {apps} to the Trash. Your memories and settings stay in {settings} and {data}; to delete them too, delete those folders yourself.',
    uninstallGo: 'Uninstall', uninstallCancel: 'Cancel',
    and: ' and ',
    uninstalling: 'Uninstalling...',
    uninstalled: 'QuoteMem is uninstalled and is in the Trash. Your memories and settings stay in {settings} and {data}. You can close this window.',
    uninstallLeft: 'QuoteMem is out of sign-in and your apps, and the memory service is stopped, but {apps} could not be moved to the Trash ({why}). A Finder window shows it: drag it to the Trash (Finder may ask for an administrator\'s password). Your memories and settings stay in {settings} and {data}.',
    uninstallKept: 'Kept, because another QuoteMem uses it: {items}',
    uninstallFailed: 'QuoteMem could not finish uninstalling, so nothing was moved to the Trash. It could not change: {steps}. You can try again.',
    uninstallSettingsElsewhere: 'QuoteMem Settings was not beside QuoteMem; if you keep it elsewhere, drag it to the Trash.',
    uninstallHandedOff: 'Uninstall QuoteMem is open: click Yes to remove QuoteMem. Then delete the folder {folder}. Your memories and settings stay in {settings} and {data}.',
    uninstallNotStarted: 'Uninstall QuoteMem could not be opened. Double-click Uninstall QuoteMem.exe in the folder {folder}.',
    stepAutostart: 'the start at sign-in', stepApps: 'the connected apps', stepService: 'the memory service', stepRuntime: 'the runtime record',
    whyNotWritable: 'you cannot change the folder it is in',
  },
  zh: {
    title: '设置',
    intro: 'QuoteMem 为你的 AI 应用提供长期记忆，记忆只保存在这台电脑上。选好模型、连接应用，然后保存。',
    models: '模型',
    embeddingSource: '记忆检索向量模型',
    remoteEmbedding: '使用上方配置的远程服务',
    localInfo: '选择本地模型后会从 GitHub 的 Haidass_rs 下载并校验引擎和权重。对话仍使用原服务。腾讯声明 Youtu 不面向欧盟境内使用。',
    downloading: '正在下载并校验 {model}…',
    readyLocal: '已就绪，后续启动将复用本地缓存。',
    downloadFailed: '下载失败，请检查 GitHub 连接、运行环境和磁盘空间后重试。',
    rebuild: '当前记忆库绑定了其他模型。请先用 quotemem rebuild 重建到新目录。',
    presetLocal: '快速（推荐）· DeepSeek V4.1 Flash（不思考）搭配本地向量模型',
    presetFast: '快速（推荐）：DeepSeek V4.1 Flash（不思考）+ Qwen3.7 向量模型，几秒内存好记忆。',
    presetDefault: '细致：同样的模型，打开思考。更慢，费用更高。',
    presetCustom: '自定义：你自己的 OpenAI 兼容接口',
    key: '阿里云百炼（Model Studio）API Key',
    keySaved: '已保存一个 Key，留空则保留。',
    keyWhere: '在这里获取 Key（中国内地地域）：',
    chatUrl: '对话模型 Base URL', chatModel: '对话模型名称', chatKey: '对话模型 API Key',
    structured: '结构化输出', reasoning: '思考',
    reasoningDefault: '服务商默认', reasoningOff: '关闭', reasoningHigh: '高',
    embedUrl: '向量模型 Base URL（留空：同对话模型）', embedModel: '向量模型名称', embedKey: '向量模型 API Key（留空：同对话模型）',
    review: '新记忆的审核',
    reviewStandard: '标准（推荐）：可能更新已有记忆时由模型审核',
    reviewFast: '快速：只用本地规则',
    reviewFull: '完整：每条新记忆都由模型审核',
    reviewFixed: '记忆库已经建立，审核方式保持不变。',
    check: '检查 Key', checking: '正在检查（每个模型调用一次）……',
    checkOk: 'Key 可用。',
    checkKey: 'Key 被拒绝。请使用百炼中国内地地域的 Key，不要用 DeepSeek 平台的 Key。',
    checkArrears: '阿里云账号欠费，请充值后再检查。',
    checkRate: '服务商限流或额度用完，请稍后再试。',
    checkConfig: '这些设置被拒绝。',
    checkRuntime: '无法运行检查。',
    checkOther: '检查失败。',
    apps: '连接你的应用',
    appsHint: '勾选的应用会在 MCP 设置中加入 "quotemem"（下方显示文件位置）。取消勾选会把 QuoteMem 从该应用中移除。',
    noApps: '这台电脑上没有找到支持的应用（WorkBuddy、Claude Desktop、Cherry Studio、Cursor）。请先安装并打开一次，再从 QuoteMem 重新打开本页面。',
    connected: '已连接', replaces: '会替换它原有的 "quotemem" 条目（保留备份）；勾选后才替换',
    missingWorkBuddy: '这里没有找到 WorkBuddy。如果你使用它，请先打开一次 WorkBuddy，再从 QuoteMem（QuoteMem Settings）重新打开本页面并勾选它；或者在 WorkBuddy 的 设置 > MCP > 添加 中手动加入下面的条目，然后点“信任”。',
    rule: '让 WorkBuddy 自动使用记忆（添加规则文件：{file}）',
    ruleOther: '{file} 已存在且不是 QuoteMem 写的，保持不变。',
    paste: '请手动添加：设置 > MCP 服务器 > 添加服务器 > 从 JSON 导入。',
    problem: '这个文件无法安全修改：{problem}。请手动添加以下条目：',
    copy: '复制', copied: '已复制',
    autostart: '开机启动',
    autostartLabel: '登录这台电脑时自动启动 QuoteMem',
    autostartOther: '当前的开机启动项指向另一个文件夹：{target}。保存后改为这里。',
    save: '保存并启动', saving: '正在保存并启动记忆服务……',
    close: '不保存，关闭',
    closed: '可以关闭这个窗口了。',
    fix: '请修改标红的项目。',
    missing: '必填', invalid: '格式不对', url: '需要 https 地址，且不含用户名和密码', fixed: '已有记忆库，不能修改',
    saved: '设置已保存到 {file}。',
    appConnected: '{name}：已连接。', appRemoved: '{name}：已移除 QuoteMem。', appFailed: '{name}：未修改。{detail}',
    nextWorkBuddy: '在 WorkBuddy 中：打开 设置 > MCP，为 quotemem 点击「信任」，然后重启 WorkBuddy。',
    nextClaude: '完全退出 Claude Desktop（包括托盘图标），再重新打开。',
    nextCursor: '重启 Cursor。',
    running: '记忆服务已在运行。',
    notRunning: '记忆服务没有启动：{detail}',
    opening: '正在打开记忆控制台……',
    openFailed: '控制台没有打开：{detail}',
    done: '完成。QuoteMem 正在运行，可以关闭这个窗口了。',
    error: '出错了：{detail}',
    transient: 'QuoteMem 正在临时位置运行（在 zip 压缩包里，或在磁盘映像里）。请先把整个文件夹解压出来（Mac 上把 QuoteMem 拖到“应用程序”），再从那里打开 QuoteMem。',
    uninstall: '卸载',
    uninstallHint: '从这台电脑移除 QuoteMem。记忆和设置会保留。',
    uninstallHintWindows: '会打开 Uninstall QuoteMem，它会先询问。',
    uninstallButton: '卸载 QuoteMem…',
    uninstallConfirm: '会关闭开机启动，把 QuoteMem 从已连接的应用中移除（WorkBuddy、Claude Desktop、Cursor，以及 WorkBuddy 的规则文件），停止记忆服务，并把 {apps} 移到废纸篓。记忆和设置保留在 {settings} 和 {data}；如果也要删除，请自己删除这两个文件夹。',
    uninstallGo: '卸载', uninstallCancel: '取消',
    and: ' 和 ',
    uninstalling: '正在卸载……',
    uninstalled: 'QuoteMem 已卸载，已移到废纸篓。记忆和设置保留在 {settings} 和 {data}。可以关闭这个窗口了。',
    uninstallLeft: 'QuoteMem 已从登录项和应用中移除，记忆服务已停止，但 {apps} 没能移到废纸篓（{why}）。Finder 窗口里显示了它：请把它拖到废纸篓（Finder 可能要求输入管理员密码）。记忆和设置保留在 {settings} 和 {data}。',
    uninstallKept: '另一个 QuoteMem 正在使用，保持不变：{items}',
    uninstallFailed: 'QuoteMem 没能完成卸载，因此没有移到废纸篓。未能修改：{steps}。可以再试一次。',
    uninstallSettingsElsewhere: 'QuoteMem Settings 不在 QuoteMem 旁边；如果放在别处，请自己把它拖到废纸篓。',
    uninstallHandedOff: '“Uninstall QuoteMem” 已打开：点“是”移除 QuoteMem，然后删除文件夹 {folder}。记忆和设置保留在 {settings} 和 {data}。',
    uninstallNotStarted: '没能打开 Uninstall QuoteMem。请双击文件夹 {folder} 里的 Uninstall QuoteMem.exe。',
    stepAutostart: '开机启动', stepApps: '已连接的应用', stepService: '记忆服务', stepRuntime: '运行时记录',
    whyNotWritable: '没有修改它所在文件夹的权限',
  },
};

// The one-time code, traded for the page's session code by the first /api/state.
let token = new URLSearchParams(location.hash.slice(1)).get('k') || '';
history.replaceState(null, '', '/');
let lang = (navigator.language || '').toLowerCase().startsWith('zh') ? 'zh' : 'en';
let state = null;
// The app choices made on this page: {tool: {on, rule}}.
const chosen = {};

const $ = (id) => document.getElementById(id);
const t = (name, vars = {}) => (TEXT[lang][name] ?? TEXT.en[name] ?? name).replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? ''));

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (name === 'text') node.textContent = value;
    else if (name === 'class') node.className = value;
    else if (value === true) node.setAttribute(name, '');
    else if (value !== false && value != null) node.setAttribute(name, value);
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

function translate() {
  document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
  for (const node of document.querySelectorAll('[data-t]')) node.textContent = t(node.dataset.t);
  $('lang').textContent = lang === 'zh' ? 'English' : '中文';
  if (state) {
    showPreset();
    $('key').placeholder = state.saved.hasKey ? t('keySaved') : '';
    $('chatKey').placeholder = state.saved.hasKey ? t('keySaved') : '';
    $('embedKey').placeholder = state.saved.hasEmbedKey ? t('keySaved') : '';
    renderApps();
    renderAutostart();
    renderUninstall();
  }
}

async function api(route, body) {
  const options = { headers: { 'x-quotemem-setup': token } };
  if (body !== undefined) {
    options.method = 'POST';
    options.headers['content-type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const response = await fetch(route, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

const preset = () => document.querySelector('input[name="preset"]:checked')?.value ?? 'fast';

function form() {
  const value = (id) => $(id).value;
  return {
    preset: preset(), key: value('key'), review: value('review'),
    chatUrl: value('chatUrl'), chatModel: value('chatModel'), chatKey: value('chatKey'),
    structured: value('structured'), reasoning: value('reasoning'),
    localModel: value('localModel'),
    ...(!value('localModel') && { embedUrl: value('embedUrl'), embedModel: value('embedModel'), embedKey: value('embedKey') }),
  };
}

function showPreset() {
  const custom = preset() === 'custom';
  $('custom').hidden = !custom;
  $('presetKey').hidden = custom;
  const local = Boolean($('localModel').value);
  $('remoteFields').hidden = local;
  document.querySelector('[data-t="presetFast"]').textContent = t(local ? 'presetLocal' : 'presetFast');
}

async function selectEmbedding() {
  showPreset();
  const model = $('localModel').value;
  const status = $('localStatus');
  status.textContent = '';
  if (!model) return;
  status.className = '';
  status.textContent = t('downloading', { model });
  const buttons = [$('localModel'), $('save'), $('check')];
  const disabled = buttons.map((button) => button.disabled);
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const result = await api('/api/prepare-embeddings', { model });
    if (!result.ok) throw new Error();
    status.className = 'good';
    status.textContent = t('readyLocal');
  } catch {
    status.className = 'bad';
    status.textContent = t('downloadFailed');
  } finally {
    buttons.forEach((button, i) => { button.disabled = disabled[i]; });
  }
}

function markProblems(problems) {
  for (const node of document.querySelectorAll('.wrong')) node.classList.remove('wrong');
  for (const node of document.querySelectorAll('.why')) node.remove();
  for (const { field, code: why } of problems ?? []) {
    const input = $(field) ?? $(field === 'preset' ? 'models' : field);
    if (!input) continue;
    input.classList.add('wrong');
    input.after(el('span', { class: 'why bad', text: t(why) }));
  }
}

function renderApps() {
  const list = $('appList');
  list.replaceChildren();
  // Only the WorkBuddy entry to paste (the page adds it when WorkBuddy is not found): no app here.
  if (state.apps.every((app) => app.missing)) list.append(el('p', { class: 'hint', text: t('noApps') }));
  for (const app of state.apps) {
    const box = el('div', { class: 'app' });
    if (app.action === 'write') {
      // Ticked: as chosen on this page, else connected already, else every app on a first setup
      // except one whose own "quotemem" entry would be replaced (the user ticks that one).
      const checked = chosen[app.tool]?.on ?? (app.connected || (!state.configured && !app.replaces));
      const input = el('input', { type: 'checkbox', id: `app-${app.tool}`, checked });
      input.addEventListener('change', () => { chosen[app.tool] = { ...chosen[app.tool], on: input.checked }; renderApps(); });
      const status = [app.connected ? t('connected') : null, app.replaces ? t('replaces') : null].filter(Boolean).join('; ');
      box.append(el('label', { class: 'choice' }, input, ` ${app.name}`, status ? el('span', { class: 'hint', text: ` (${status})` }) : null));
      box.append(el('div', { class: 'file', text: app.file }));
      if (app.rule) {
        if (app.rule.state === 'other') box.append(el('p', { class: 'hint', text: t('ruleOther', { file: app.rule.file }) }));
        else {
          const ruleOn = chosen[app.tool]?.rule ?? (app.rule.state === 'ours' || !app.connected);
          const rule = el('input', { type: 'checkbox', id: `rule-${app.tool}`, checked: ruleOn, disabled: !input.checked });
          rule.addEventListener('change', () => { chosen[app.tool] = { ...chosen[app.tool], on: input.checked, rule: rule.checked }; });
          box.append(el('label', { class: 'choice sub' }, rule, ` ${t('rule', { file: app.rule.file })}`));
        }
      }
    } else {
      box.append(el('div', { class: 'name', text: app.name }));
      box.append(el('p', { class: 'hint', text: app.problem ? t('problem', { problem: app.problem }) : t(app.missing ? 'missingWorkBuddy' : 'paste') }));
      const pre = el('pre', { text: app.snippet });
      const copy = el('button', { type: 'button', class: 'link', text: t('copy') });
      copy.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(app.snippet);
          copy.textContent = t('copied');
        } catch {
          const range = document.createRange();
          range.selectNodeContents(pre);
          getSelection().removeAllRanges();
          getSelection().addRange(range);
        }
      });
      box.append(pre, copy);
    }
    list.append(box);
  }
}

function renderAutostart() {
  const auto = state.autostart;
  $('autostartBox').hidden = !auto.supported;
  const other = auto.on && !auto.current;
  $('autostartOther').hidden = !other;
  if (other) $('autostartOther').textContent = t('autostartOther', { target: auto.target });
}

function loadAutostart() {
  const auto = state.autostart;
  $('autostart').checked = auto.supported && (auto.on || !state.configured);
}

function appChoices() {
  const out = {};
  for (const app of state.apps) {
    if (app.action !== 'write') continue;
    const on = $(`app-${app.tool}`)?.checked ?? false;
    const rule = $(`rule-${app.tool}`);
    out[app.tool] = { on, ...(rule ? { rule: rule.checked } : {}) };
  }
  return out;
}

function say(lines, cls = '') {
  const box = $('result');
  box.replaceChildren(...lines.filter(Boolean).map((line) => el('p', { class: cls, text: line })));
}

async function check() {
  const out = $('checkResult');
  out.className = '';
  out.textContent = t('checking');
  $('check').disabled = true;
  try {
    const result = await api('/api/check', { form: form() });
    markProblems(result.problems);
    if (result.problems) {
      out.textContent = t('fix');
      out.className = 'bad';
    } else if (result.ok) {
      out.textContent = t('checkOk');
      out.className = 'good';
    } else {
      const name = { key: 'checkKey', arrears: 'checkArrears', rate: 'checkRate', config: 'checkConfig', runtime: 'checkRuntime' }[result.kind] ?? 'checkOther';
      out.textContent = `${t(name)} (${[result.model, result.what].filter(Boolean).join(', ')})`;
      out.title = result.detail ?? '';
      out.className = 'bad';
    }
  } catch (error) {
    out.textContent = t('error', { detail: error.message });
    out.className = 'bad';
  } finally {
    $('check').disabled = false;
  }
}

async function save() {
  $('save').disabled = true;
  say([t('saving')]);
  try {
    const body = { form: form(), apps: appChoices() };
    if (state.autostart.supported) body.autostart = $('autostart').checked;
    const result = await api('/api/save', body);
    markProblems(result.problems);
    if (!result.ok) {
      say([t(result.transient ? 'transient' : 'fix')], 'bad');
      $('save').disabled = false;
      return;
    }
    const lines = [t('saved', { file: result.envFile })];
    const next = [];
    for (const app of result.apps) {
      if (app.done === 'connected') {
        lines.push(t('appConnected', { name: app.name }));
        next.push(t({ workbuddy: 'nextWorkBuddy', 'claude-desktop': 'nextClaude', cursor: 'nextCursor' }[app.tool]));
      } else if (app.done === 'removed') lines.push(t('appRemoved', { name: app.name }));
      else lines.push(t('appFailed', { name: app.name, detail: app.lines.join(' ') }));
    }
    if (result.autostart) lines.push(result.autostart.message);
    lines.push(result.service.code === 0 ? t('running') : t('notRunning', { detail: result.service.message }));
    say([...lines, ...next, result.service.code === 0 ? t('opening') : null]);
    if (result.service.code !== 0) {
      $('save').disabled = false;
      return;
    }
    const opened = await api('/api/open', {});
    say([...lines, ...next, opened.code === 0 ? t('done') : t('openFailed', { detail: opened.message })]);
    for (const node of document.querySelectorAll('input, select, button')) node.disabled = true;
  } catch (error) {
    say([t('error', { detail: error.message })], 'bad');
    $('save').disabled = false;
  }
}

// --- uninstall: the desktop app only (state.uninstall: trash on a Mac, exe on Windows) ---

/** Disable every enabled control; returns what enables them again. */
function lockPage() {
  const enabled = [...document.querySelectorAll('input, select, button')].filter((node) => !node.disabled);
  for (const node of enabled) node.disabled = true;
  return () => { for (const node of enabled) node.disabled = false; };
}

function renderUninstall() {
  const box = state.uninstall;
  $('uninstallBox').hidden = !box;
  if (!box) return;
  $('uninstallHint').textContent = box.kind === 'exe' ? `${t('uninstallHint')} ${t('uninstallHintWindows')}` : t('uninstallHint');
  if (box.kind !== 'trash') return;
  // The apps that go to the Trash, as the server found them: QuoteMem, and QuoteMem Settings
  // when it is beside QuoteMem.
  const apps = box.apps.map((file) => file.split('/').pop().replace(/\.app$/, ''));
  const confirm = t('uninstallConfirm', { apps: apps.join(t('and')), settings: box.settingsDir, data: box.dataDir });
  $('uninstallConfirmText').textContent = apps.includes('QuoteMem Settings') ? confirm : `${confirm} ${t('uninstallSettingsElsewhere')}`;
}

function showUninstall(lines, detail = null) {
  const out = lines.filter(Boolean).map(([text, cls]) => el('p', { class: cls ?? '', text }));
  if (detail) out.push(el('pre', { text: detail }));
  $('uninstallResult').replaceChildren(...out);
}

const STEP_TEXT = { autostart: 'stepAutostart', apps: 'stepApps', service: 'stepService', runtime: 'stepRuntime' };

/** The lines of a Mac uninstall's report (desktop.mjs uninstallDesktop). */
function reportLines(report) {
  const folders = { settings: report.settingsDir, data: report.dataDir };
  const name = (item) => t(STEP_TEXT[item.step] ?? item.step);
  const failed = report.steps.filter((item) => !item.ok);
  const kept = report.steps.filter((item) => item.kept);
  const lines = [];
  if (report.code === 1) lines.push([t('uninstallFailed', { steps: failed.map(name).join(', ') }), 'bad']);
  else if (report.left.length > 0) {
    lines.push([t('uninstallLeft', {
      ...folders,
      apps: report.left.map((item) => item.path.split('/').pop()).join(', '),
      why: report.left.map((item) => (item.why === 'not-writable' ? t('whyNotWritable') : item.why)).join('; '),
    }), 'bad']);
  } else lines.push([t('uninstalled', folders), 'good']);
  if (kept.length > 0) lines.push([t('uninstallKept', { items: kept.map((item) => `${name(item)} (${item.kept})`).join('; ') })]);
  if (report.notes.includes('settings-elsewhere')) lines.push([t('uninstallSettingsElsewhere')]);
  return lines;
}

async function uninstall() {
  const box = state.uninstall;
  $('uninstallConfirm').hidden = true;
  const unlock = lockPage();
  showUninstall([[t('uninstalling')]]);
  try {
    const result = await api('/api/uninstall', { confirm: true });
    if (box.kind === 'exe') {
      if (result.handedOff) showUninstall([[t('uninstallHandedOff', { folder: result.folder, settings: box.settingsDir, data: box.dataDir })]]);
      else {
        showUninstall([[t('uninstallNotStarted', { folder: result.folder }), 'bad']]);
        unlock();
      }
      return;
    }
    // Uninstalled: the page's server has stopped, so the page stays as it is (every control off).
    const failedLines = result.steps.filter((item) => !item.ok).flatMap((item) => item.lines);
    showUninstall(reportLines(result), result.code === 1 ? failedLines.join('\n') : null);
    if (result.code === 1) unlock();
  } catch (error) {
    showUninstall([[t('error', { detail: error.message }), 'bad']]);
    unlock();
  }
}

async function load() {
  translate();
  if (!token) {
    $('fatal').textContent = t('error', { detail: 'no code' });
    $('fatal').hidden = false;
    return;
  }
  try {
    state = await api('/api/state');
    token = state.session;
  } catch (error) {
    $('fatal').textContent = t('error', { detail: error.message });
    $('fatal').hidden = false;
    return;
  }
  if (state.transient) {
    $('fatal').textContent = t('transient');
    $('fatal').hidden = false;
    $('save').disabled = true;
  }
  const saved = state.saved;
  for (const [model, size] of state.localModels) {
    $('localModel').append(el('option', { value: model, text: model + ' · ' + size }));
  }
  $('localModel').value = saved.localModel || '';
  $('localModel').addEventListener('change', selectEmbedding);
  const start = saved.preset ?? 'fast';
  const radio = document.querySelector(`input[name="preset"][value="${start}"]`);
  if (radio) radio.checked = true;
  $('keyUrl').href = state.keyUrl;
  $('keyUrl').textContent = new URL(state.keyUrl).host;
  if (saved.preset === 'custom') {
    $('chatUrl').value = saved.chatUrl;
    $('chatModel').value = saved.chatModel;
    $('structured').value = saved.structured;
    $('reasoning').value = saved.reasoning;
    $('embedUrl').value = saved.embedUrl === saved.chatUrl ? '' : saved.embedUrl;
    $('embedModel').value = saved.localModel ? '' : saved.embedModel;
  }
  $('review').value = saved.review;
  $('review').disabled = saved.reviewFixed;
  $('reviewFixed').hidden = !saved.reviewFixed;
  loadAutostart();
  translate();
}

document.addEventListener('DOMContentLoaded', () => {
  for (const radio of document.querySelectorAll('input[name="preset"]')) radio.addEventListener('change', showPreset);
  $('lang').addEventListener('click', () => {
    lang = lang === 'zh' ? 'en' : 'zh';
    translate();
  });
  $('check').addEventListener('click', check);
  $('save').addEventListener('click', save);
  // On a Mac the page asks first; on Windows Uninstall QuoteMem.exe asks.
  $('uninstall').addEventListener('click', () => {
    if (state?.uninstall?.kind === 'trash') $('uninstallConfirm').hidden = false;
    else if (state?.uninstall) uninstall();
  });
  $('uninstallGo').addEventListener('click', uninstall);
  $('uninstallCancel').addEventListener('click', () => { $('uninstallConfirm').hidden = true; });
  $('close').addEventListener('click', async () => {
    try { await api('/api/close', {}); } catch { /* already stopped */ }
    for (const node of document.querySelectorAll('input, select, button')) node.disabled = true;
    say([t('closed')]);
  });
  load();
});
