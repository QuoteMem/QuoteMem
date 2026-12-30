// The QuoteMem setup page (served by `quotemem setup --ui` on 127.0.0.1).
// The one-time code arrives in the URL's fragment; it is taken out of the
// address bar at once and traded for the page's session code, which every
// later request sends as a header. Keys typed here go only to this
// computer's setup server.
'use strict';

const TEXT = {
  en: {
    title: 'setup',
    win32: 'Quit connected apps and stop memory from the tray. Close Settings. '
      + 'Extract the zip to a separate folder and run QuoteMem.exe. '
      + 'Check sign-in and connected apps.',
    darwin: 'Quit connected apps and stop memory from the menu bar. Close Settings. '
      + 'Open the disk image, replace both apps in Applications and open QuoteMem.',
    download: 'Download QuoteMem {version}',
    preparing: 'QuoteMem {version} is available.',
    updated: 'QuoteMem was updated from {from} to {version}.',
    stopUpdates: 'Turn off Automatic updates under Service in the console settings.',
    permission: 'QuoteMem cannot replace this app. '
      + 'Install it in a writable folder or ask your administrator.',
    intro: 'QuoteMem gives your AI apps a long-term memory that stays on this computer. Choose the models, connect your apps, and save.',
    sampleTitle: 'Demo mode',
    sampleHint: 'Explore sample memories in Parallel City. No key needed. '
      + 'Changes stay in a separate folder. Local search downloads about 667 MB once.',
    sample: 'Open demo',
    sampleOpening: 'Opening demo mode…',
    sampleBlocked: 'Allow pop-ups for this page, then try again.',
    sampleFailed: 'Could not open the demo. Close any other demo window and try again.',
    models: 'Models',
    presetFast: 'Fast (recommended): DeepSeek V4.1 Flash with thinking off, Qwen3.7 embeddings. Saves memories in seconds.',
    presetDefault: 'Careful: the same models with thinking on. Slower and costs more.',
    localWait: 'Preparing the local embedding model. Keep this window open.',
    downloading: 'Downloading {name} from {source}: {have} of {size} MB ({percent}%).',
    downloadingAt: 'Downloading {name} from {source}: {have} of {size} MB ({percent}%), {speed} MB/s, about {left} left.',
    downloadStopped: 'The download of {name} from {source} stopped. {have} of {size} MB are kept. Trying again in {wait} s.',
    downloaded: 'Downloaded {name}. Checking it.',
    minutes: '{n} min', seconds: '{n} s',
    presetLocal: 'Local Qwen3 0.6B embeddings (about 665 MB on first use). DeepSeek chat still uses Model Studio.',
    localChoice: 'Run Qwen3 0.6B embeddings here (about 665 MB download)',
    localBinding: 'Choose a personal store outside the demo folder. If the store uses another embedding model, rebuild it with `quotemem rebuild` first. A local model also needs QUOTEMEM_EMBED_COMMAND and QUOTEMEM_EMBED_SEND_DIMENSIONS removed.',
    presetCustom: 'Custom: your own OpenAI-compatible endpoints',
    key: 'Alibaba Cloud Model Studio (Bailian) API key',
    keySaved: 'A key is saved. Leave this empty to keep it.',
    keyWhere: 'Get a key (China region) at',
    chatUrl: 'Chat model base URL', chatModel: 'Chat model name', chatKey: 'Chat API key',
    structured: 'Structured output', reasoning: 'Thinking',
    reasoningDefault: 'Ask to turn it off if a reply shows thinking',
    reasoningOff: 'Ask to turn it off from the start', reasoningHigh: 'High',
    embedUrl: 'Embedding base URL (empty: the chat URL)', embedModel: 'Embedding model name', embedKey: 'Embedding API key (empty: the chat key on the same host, none for a server on this computer)',
    review: 'Review of new memories',
    reviewStandard: 'standard (recommended): the model checks memories that may update stored ones',
    reviewFast: 'fast: local rules only',
    reviewFull: 'full: the model checks every new memory',
    reviewFixed: 'Your memory store already exists, so its review stays as it is.',
    checkCost: 'Your provider may charge for checks. Embedding calibration may need extra calls.',
    check: 'Check key', checking: 'Checking the models...',
    checkOk: 'Both models answer.',
    checkCustomKey: 'The key was refused. Check the key for this provider.',
    checkKey: 'The key was refused. Use a Model Studio key from the China region, not a DeepSeek key.',
    checkArrears: 'The provider account is overdue. Top it up, then check again.',
    checkJudge: 'judge model',
    checkWaiting: 'The service is waiting for a model and will retry. {why}',
    'check-model_pattern': 'The reply does not match the full model name pattern {pattern}. '
      + 'Check {setting}.',
    'check-other_model': 'Check the model name against the name the provider returns.',
    'check-unknown_model': 'Check the model name. For a local model, make sure it is installed at the given address.',
    'check-not_found': 'Check the base address and model name. For a local model, make sure it is installed at that address.',
    'check-program_slow': 'The model on this computer did not answer in time. It may still be loading. Try again shortly.',
    'check-lookup_failed': 'The host name could not be resolved. Check the provider address.',
    'check-connection_refused': 'Connection refused. Check the port in the provider address.',
    'check-vector_too_long': 'Choose an embedding model with shorter vectors for this store.',
    'check-proxy_failed': 'The proxy connection failed. Check the service’s proxy settings.',
    'check-certificate_invalid': 'TLS verification failed. Check the server’s certificate chain.',
    'check-certificate_time': 'The certificate is outside its valid dates. Check the clock.',
    'check-tls_failed': 'The TLS connection failed. Check whether the server supports HTTPS.',
    checkRate: 'The provider is rate limiting or out of quota. Try again later.',
    checkConfig: 'These settings were refused.',
    checkRuntime: 'The check could not run.', checkTimeout: 'The check took too long. Try again.',
    checkAccess: 'The provider does not allow this. Activate the model, and check that your account and key may use it.',
    checkUnavailable: 'The model could not be reached or downloaded. Check the internet connection, then try again.',
    checkOther: 'The check failed.', checkChat: 'chat model', checkEmbedding: 'embedding model',
    apps: 'Connect your apps',
    appsHint: 'Ticked apps get a "quotemem" entry in their MCP settings (the file is shown). Untick an app to take QuoteMem out of it again.',
    noApps: 'No supported app was found on this computer (WorkBuddy, Claude Desktop, Cherry Studio, Cursor). Install and open one once, then open this page again from QuoteMem.',
    connected: 'connected', replaces: 'its own "quotemem" entry is replaced (a backup is kept); tick it to replace',
    missingWorkBuddy: 'WorkBuddy was not found here. If you use it, open it once, then open this page again from QuoteMem (QuoteMem Settings) and tick it. Or add this entry yourself in WorkBuddy: Settings > MCP > Add, then click Trust.',
    rule: 'Let WorkBuddy use memory on its own (adds a rule file: {file})',
    ruleOther: '{file} exists and is not QuoteMem\'s; it is kept.',
    paste: 'Add this entry yourself: Settings > MCP Servers > Add Server > Import from JSON.',
    problem: 'This file cannot be changed safely. {why}Add this entry yourself:',
    copy: 'Copy', copied: 'Copied',
    autostart: 'Start at sign-in',
    autostartLabel: 'Start QuoteMem when I sign in to this computer',
    autostartOther: 'The current entry starts QuoteMem from another folder: {target}. Saving points it here.',
    save: 'Save and start', saving: 'Saving and starting the memory service...',
    close: 'Close without saving', closeSaved: 'Close',
    closed: 'You can close this window.',
    fix: 'Please fix the fields marked in red.',
    missing: 'needed', invalid: 'not valid', url: 'an https URL without a user name or password', fixed: 'cannot change for an existing store',
    saved: 'Settings saved to {file}.',
    appConnected: '{name}: connected.', appRemoved: '{name}: QuoteMem taken out.', appFailed: '{name}: not changed. {why}',
    appIncomplete: '{name} could not finish the change. Try again.',
    nextWorkBuddy: 'In WorkBuddy: open Settings > MCP, click Trust for quotemem, then restart WorkBuddy.',
    nextClaude: 'Quit Claude Desktop fully (also from the tray) and start it again.',
    nextCursor: 'Restart Cursor.',
    running: 'The memory service is running.',
    notRunning: 'The memory service did not start. {why}',
    opening: 'Opening the memory console...',
    openFailed: 'The console did not open. {why}',
    openNext: 'To open it, click the QuoteMem icon in the tray or menu bar, or run `quotemem open` in a terminal. You can close this window.',
    openNextApp: 'To open it, click the QuoteMem icon in the tray or menu bar, or open QuoteMem again. You can close this window.',
    done: 'Done. QuoteMem is running; you can close this window.',
    autostartFailed: 'The start at sign-in could not be changed.',
    modelsStay: 'If you chose models on the memory console, they still count before these. Undo the choice on its Settings page.',
    budgetGone: 'There is no daily budget any more. It needs the price of each model, and the prices belonged to the earlier models. Set the prices and the budget on the Settings page of the memory console.',
    error: 'Something went wrong.',
    // What the server reports, by its code: the service, the sign-in entry, an app's file, this page.
    'service-settings': 'A QUOTEMEM_ setting on this computer (the address or the token) is not valid. `quotemem doctor` names it.',
    'service-remote': 'QUOTEMEM_URL names another computer. Start and open QuoteMem there.',
    'service-no-setup': 'QuoteMem is not set up yet. Choose the models, enter the key, and save.',
    'service-disabled': 'Automatic start is off (QUOTEMEM_AUTOSTART=0). Start the service with `quotemem serve`.',
    'service-paused': 'QuoteMem was stopped, or is still stopping. Wait a moment, then try again.',
    'service-record': 'QuoteMem could not write to its settings folder. Check that you may change that folder.',
    'service-interrupted': 'The wait was stopped. The service may still be starting.',
    'service-port': 'Another program, or an older QuoteMem, answers at {url}. Stop it, then try again.',
    'service-stopped': 'It stopped soon after it started. The log says why: {log}',
    'service-no-uvx': 'uv is missing, and QuoteMem needs it here. Install uv (https://docs.astral.sh/uv/), or use the QuoteMem desktop app.',
    'service-other-url': 'Another app already started the service at a different address. Use the same QUOTEMEM_URL everywhere, or none.',
    'service-schema_mismatch': 'This data folder belongs to another release. '
      + 'QuoteMem left it unchanged. Check the folder and the version that last opened it.',
    'service-failed': 'The log may say why: {log}',
    'service-slow': 'No startup progress for {seconds} seconds. See {log}.',
    'service-unreachable': 'The service at {url} does not answer. Wait a minute, then try again.',
    'service-old': 'The service at {url} is an older release without a console. Stop it, then try again.',
    'service-token': 'The service refused the token of this computer. `quotemem doctor` says why.',
    'service-answer': 'The service answered with an error. The log may say why: {log}',
    'service-no-browser': 'No browser could be opened on this computer.',
    'autostart-on': 'QuoteMem starts when you sign in.', 'autostart-off': 'QuoteMem no longer starts when you sign in.',
    'autostart-kept': 'The sign-in entry does not start QuoteMem, so it is kept.',
    'autostart-no-app': 'The start at sign-in was not set: the QuoteMem desktop app was not found.',
    'autostart-unsupported': 'The start at sign-in works on Windows and macOS only.',
    'app-not-json': 'The file is not plain JSON. It may have comments or a trailing comma.',
    'app-not-object': 'The file does not hold a JSON object.',
    'app-bad-servers': 'In the file, "mcpServers" is not an object.',
    'app-not-found': 'The app was not found. Open it once, then save again.',
    'page-busy': 'Another step is still running. Wait until it ends, then try again.',
    'page-ended': 'This page has ended. Close this window and open the setup page again.',
    'page-fault': 'QuoteMem could not finish this step. Try again, or close this window and open the setup page again.',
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
    uninstallLeft: 'QuoteMem is out of sign-in and your apps, and the memory service is stopped, but {apps} could not be moved to the Trash{why}. A Finder window shows it: drag it to the Trash (Finder may ask for an administrator\'s password). Your memories and settings stay in {settings} and {data}.',
    uninstallKept: 'Kept, because another QuoteMem uses it: {items}',
    uninstallFailed: 'QuoteMem could not finish uninstalling, so nothing was moved to the Trash. It could not change: {steps}. You can try again.',
    uninstallSettingsElsewhere: 'QuoteMem Settings was not beside QuoteMem; if you keep it elsewhere, drag it to the Trash.',
    uninstallHandedOff: 'Uninstall QuoteMem is open: click Yes to remove QuoteMem. Then delete the folder {folder}. Your memories and settings stay in {settings} and {data}.',
    uninstallNotStarted: 'Uninstall QuoteMem could not be opened. Double-click Uninstall QuoteMem.exe in the folder {folder}.',
    stepAutostart: 'the start at sign-in', stepApps: 'the connected apps', stepService: 'the memory service', stepRuntime: 'the runtime record', stepWorkers: 'a QuoteMem program that is still running',
    whyNotWritable: ' (you cannot change the folder it is in)',
  },
  zh: {
    title: '设置',
    win32: '退出已连接的应用，从托盘停止记忆服务。关闭设置，解压到另一个文件夹，运行 QuoteMem.exe，检查登录时启动和已连接的应用。',
    darwin: '退出已连接的应用，从菜单栏停止记忆服务。关闭设置，打开磁盘映像，将两个应用都替换到“应用程序”，再打开 QuoteMem。',
    download: '下载 QuoteMem {version}',
    preparing: '有新版本 QuoteMem {version} 可用。',
    updated: 'QuoteMem 已从 {from} 更新到 {version}。',
    stopUpdates: '如需关闭，请在控制台设置的服务一栏关闭自动更新。',
    permission: 'QuoteMem 无法替换这个应用。请安装到可写的文件夹，或联系管理员。',
    intro: 'QuoteMem 为你的 AI 应用提供长期记忆，记忆只保存在这台电脑上。选好模型、连接应用，然后保存。',
    sampleTitle: '示例模式',
    sampleHint: '在镜城里体验示例记忆，无需密钥。所有改动都保存在单独的文件夹里。'
      + '本地搜索首次使用需下载约 667 MB。',
    sample: '打开示例',
    sampleOpening: '正在打开示例模式……',
    sampleBlocked: '请允许此页面打开弹窗，然后重试。',
    sampleFailed: '示例模式打不开。请先关闭其他示例窗口，再试一次。',
    models: '模型',
    presetFast: '快速（推荐）：DeepSeek V4.1 Flash（不思考）+ Qwen3.7 向量模型，几秒内存好记忆。',
    presetDefault: '细致：同样的模型，打开思考。更慢，费用更高。',
    localWait: '正在准备本机向量模型，请保持窗口打开。',
    downloading: '正在从 {source} 下载 {name}：{have} / {size} MB（{percent}%）。',
    downloadingAt: '正在从 {source} 下载 {name}：{have} / {size} MB（{percent}%），{speed} MB/s，约剩 {left}。',
    downloadStopped: '从 {source} 下载 {name} 时中断，已保留 {have} / {size} MB，{wait} 秒后重试。',
    downloaded: '{name} 已下载，正在校验。',
    minutes: '{n} 分钟', seconds: '{n} 秒',
    presetLocal: '本机运行 Qwen3 0.6B 向量模型（首次下载约 665 MB）。DeepSeek 对话仍使用百炼。',
    localChoice: '在本机运行 Qwen3 0.6B 向量模型（下载约 665 MB）',
    localBinding: '请选择示例文件夹以外的个人记忆库。如果已有的记忆库使用的是另一个向量模型，请先运行 `quotemem rebuild` 为新模型重建记忆库。使用本机模型时，还需移除 QUOTEMEM_EMBED_COMMAND 和 QUOTEMEM_EMBED_SEND_DIMENSIONS。',
    presetCustom: '自定义：你自己的 OpenAI 兼容接口',
    key: '阿里云百炼（Model Studio）API Key',
    keySaved: '已保存一个 Key，留空则保留。',
    keyWhere: '在这里获取 Key（中国内地地域）：',
    chatUrl: '对话模型 Base URL', chatModel: '对话模型名称', chatKey: '对话模型 API Key',
    structured: '结构化输出', reasoning: '思考',
    reasoningDefault: '发现模型在思考后再请求关闭', reasoningOff: '从一开始就请求关闭',
    reasoningHigh: '高',
    embedUrl: '向量模型 Base URL（留空：同对话模型）', embedModel: '向量模型名称', embedKey: '向量模型 API Key（留空：同一主机则同对话模型，本机服务可不填）',
    review: '新记忆的审核',
    reviewStandard: '标准（推荐）：可能更新已有记忆时由模型审核',
    reviewFast: '快速：只用本地规则',
    reviewFull: '完整：每条新记忆都由模型审核',
    reviewFixed: '记忆库已经建立，审核方式保持不变。',
    checkCost: '服务商可能对检查收费。校准向量模型时可能需要额外调用。',
    check: '检查 Key', checking: '正在检查模型……',
    checkOk: '两个模型都能正常回答。',
    checkCustomKey: 'Key 被拒绝。请检查这家服务商的 Key。',
    checkKey: 'Key 被拒绝。请使用百炼中国内地地域的 Key，不要用 DeepSeek 平台的 Key。',
    checkArrears: '服务商账号欠费，请充值后再检查。',
    checkJudge: '评审模型',
    checkWaiting: '服务正在等待模型响应，会自动重试。{why}',
    'check-model_pattern': '回复里的模型名称与正则表达式 {pattern} 不完全匹配。请检查 {setting}。',
    'check-other_model': '请核对填写的模型名称和服务商返回的名称。',
    'check-unknown_model': '请核对模型名称。如果用的是本机模型，请确认指定的服务已安装这个模型。',
    'check-not_found': '请核对服务地址和模型名称。如果用的是本机模型，请确认该地址的服务已安装这个模型。',
    'check-program_slow': '本机模型没有及时回答，可能还在加载。请稍后再试。',
    'check-lookup_failed': '无法解析主机名。请检查模型服务地址。',
    'check-connection_refused': '连接被拒绝。请检查模型服务地址中的端口。',
    'check-vector_too_long': '向量超过了记忆库的维度上限。请选择向量更短的模型。',
    'check-proxy_failed': '代理连接失败。请检查记忆服务使用的代理设置。',
    'check-certificate_invalid': '无法验证 TLS 证书。请检查服务器的证书链。',
    'check-certificate_time': '当前时间不在证书有效期内。请核对电脑时间。',
    'check-tls_failed': 'TLS 连接失败。请检查服务器是否支持 HTTPS。',
    checkRate: '服务商限流或额度用完，请稍后再试。',
    checkConfig: '这些设置被拒绝。',
    checkRuntime: '无法运行检查。', checkTimeout: '检查超时，请再试一次。',
    checkAccess: '服务商不允许使用。请开通这个模型，并检查账号和 Key 是否有权限。',
    checkUnavailable: '无法连接或下载模型。请检查网络后再试。',
    checkOther: '检查失败。', checkChat: '对话模型', checkEmbedding: '向量模型',
    apps: '连接你的应用',
    appsHint: '勾选的应用会在 MCP 设置中加入 "quotemem"（下方显示文件位置）。取消勾选会把 QuoteMem 从该应用中移除。',
    noApps: '这台电脑上没有找到支持的应用（WorkBuddy、Claude Desktop、Cherry Studio、Cursor）。请先安装并打开一次，再从 QuoteMem 重新打开本页面。',
    connected: '已连接', replaces: '会替换它原有的 "quotemem" 条目（保留备份）；勾选后才替换',
    missingWorkBuddy: '这里没有找到 WorkBuddy。如果你使用它，请先打开一次 WorkBuddy，再从 QuoteMem（QuoteMem Settings）重新打开本页面并勾选它；或者在 WorkBuddy 的 设置 > MCP > 添加 中手动加入下面的条目，然后点“信任”。',
    rule: '让 WorkBuddy 自动使用记忆（添加规则文件：{file}）',
    ruleOther: '{file} 已存在且不是 QuoteMem 写的，保持不变。',
    paste: '请手动添加：设置 > MCP 服务器 > 添加服务器 > 从 JSON 导入。',
    problem: '这个文件无法安全修改。{why}请手动添加以下条目：',
    copy: '复制', copied: '已复制',
    autostart: '开机启动',
    autostartLabel: '登录这台电脑时自动启动 QuoteMem',
    autostartOther: '当前的开机启动项指向另一个文件夹：{target}。保存后改为这里。',
    save: '保存并启动', saving: '正在保存并启动记忆服务……',
    close: '不保存，关闭', closeSaved: '关闭',
    closed: '可以关闭这个窗口了。',
    fix: '请修改标红的项目。',
    missing: '必填', invalid: '格式不对', url: '需要 https 地址，且不含用户名和密码', fixed: '已有记忆库，不能修改',
    saved: '设置已保存到 {file}。',
    appConnected: '{name}：已连接。', appRemoved: '{name}：已移除 QuoteMem。', appFailed: '{name}：未修改。{why}',
    appIncomplete: '{name} 的更改未完成，请重试。',
    nextWorkBuddy: '在 WorkBuddy 中：打开 设置 > MCP，为 quotemem 点击「信任」，然后重启 WorkBuddy。',
    nextClaude: '完全退出 Claude Desktop（包括托盘图标），再重新打开。',
    nextCursor: '重启 Cursor。',
    running: '记忆服务已在运行。',
    notRunning: '记忆服务没有启动。{why}',
    opening: '正在打开记忆控制台……',
    openFailed: '控制台没有打开。{why}',
    openNext: '要打开它，请点托盘或菜单栏里的 QuoteMem 图标，或在终端运行 `quotemem open`。这个窗口可以关闭了。',
    openNextApp: '要打开它，请点托盘或菜单栏里的 QuoteMem 图标，或再打开一次 QuoteMem。这个窗口可以关闭了。',
    done: '完成。QuoteMem 正在运行，可以关闭这个窗口了。',
    autostartFailed: '开机启动没能修改。',
    modelsStay: '如果你在记忆控制台里选过模型，那个选择仍然优先于这里的设置。请在控制台的“设置”页撤销它。',
    budgetGone: '每日预算已经取消：它要按每个模型的价格来算，而原来的价格属于换掉的模型。请在记忆控制台的“设置”页重新填写价格和预算。',
    error: '出错了。',
    'service-settings': '这台电脑上的某个 QUOTEMEM_ 设置（地址或令牌）无效。运行 `quotemem doctor` 可以看到是哪一个。',
    'service-remote': 'QUOTEMEM_URL 指向另一台电脑。请在那台电脑上启动并打开 QuoteMem。',
    'service-no-setup': 'QuoteMem 还没有设置好。请选择模型、填写 Key，然后保存。',
    'service-disabled': '自动启动已关闭（QUOTEMEM_AUTOSTART=0）。请用 `quotemem serve` 启动服务。',
    'service-paused': 'QuoteMem 已停止，或正在停止。请稍等片刻再试。',
    'service-record': 'QuoteMem 无法写入它的设置文件夹。请检查你是否有修改这个文件夹的权限。',
    'service-interrupted': '等待被中断，服务可能仍在启动。',
    'service-port': '{url} 上运行着另一个程序，或旧版 QuoteMem。请先停止它，再试一次。',
    'service-stopped': '服务启动后很快就停止了。原因见日志：{log}',
    'service-no-uvx': '这里需要 uv，但没有找到。请安装 uv（https://docs.astral.sh/uv/），或使用 QuoteMem 桌面应用。',
    'service-other-url': '另一个应用已经用不同的地址启动了服务。请在所有应用中使用同一个 QUOTEMEM_URL，或都不设置。',
    'service-schema_mismatch': '这个数据文件夹由另一个版本创建。QuoteMem 没有改动其中的内容。'
      + '请检查文件夹以及上次打开它的版本。',
    'service-failed': '原因可能在日志里：{log}',
    'service-slow': '启动已持续 {seconds} 秒没有新进展。请查看 {log}。',
    'service-unreachable': '{url} 上的服务没有响应。请等一分钟再试。',
    'service-old': '{url} 上的服务是旧版本，没有控制台。请先停止它，再试一次。',
    'service-token': '服务拒绝了这台电脑的令牌。运行 `quotemem doctor` 可以查看原因。',
    'service-answer': '服务返回了错误。原因可能在日志里：{log}',
    'service-no-browser': '这台电脑上没能打开浏览器。',
    'autostart-on': '登录时会自动启动 QuoteMem。', 'autostart-off': '登录时不再自动启动 QuoteMem。',
    'autostart-kept': '现有的开机启动项启动的不是 QuoteMem，因此保持不变。',
    'autostart-no-app': '没有设置开机启动：找不到 QuoteMem 桌面应用。',
    'autostart-unsupported': '开机启动只支持 Windows 和 macOS。',
    'app-not-json': '这个文件不是标准 JSON，可能有注释或多余的逗号。',
    'app-not-object': '这个文件的内容不是 JSON 对象。',
    'app-bad-servers': '文件中的 "mcpServers" 不是对象。',
    'app-not-found': '没有找到这个应用。请先打开它一次，再保存。',
    'page-busy': '另一个步骤还在运行。请等它结束再试。',
    'page-ended': '这个页面已经失效。请关闭窗口，再重新打开设置页面。',
    'page-fault': 'QuoteMem 没能完成这一步。请再试一次，或关闭窗口后重新打开设置页面。',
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
    uninstallLeft: 'QuoteMem 已从登录项和应用中移除，记忆服务已停止，但 {apps} 没能移到废纸篓{why}。Finder 窗口里显示了它：请把它拖到废纸篓（Finder 可能要求输入管理员密码）。记忆和设置保留在 {settings} 和 {data}。',
    uninstallKept: '另一个 QuoteMem 正在使用，保持不变：{items}',
    uninstallFailed: 'QuoteMem 没能完成卸载，因此没有移到废纸篓。未能修改：{steps}。可以再试一次。',
    uninstallSettingsElsewhere: 'QuoteMem Settings 不在 QuoteMem 旁边；如果放在别处，请自己把它拖到废纸篓。',
    uninstallHandedOff: '“Uninstall QuoteMem” 已打开：点“是”移除 QuoteMem，然后删除文件夹 {folder}。记忆和设置保留在 {settings} 和 {data}。',
    uninstallNotStarted: '没能打开 Uninstall QuoteMem。请双击文件夹 {folder} 里的 Uninstall QuoteMem.exe。',
    stepAutostart: '开机启动', stepApps: '已连接的应用', stepService: '记忆服务', stepRuntime: '运行时记录', stepWorkers: '仍在运行的 QuoteMem 程序',
    whyNotWritable: '（没有修改它所在文件夹的权限）',
  },
};

// The one-time code, traded for the page's session code by the first /api/state.
let token = new URLSearchParams(location.hash.slice(1)).get('k') || '';
history.replaceState(null, '', '/');
let lang = (navigator.language || '').toLowerCase().startsWith('zh') ? 'zh' : 'en';
let state = null;
let closed = false;
// The app choices made on this page: {tool: {on, rule}}.
const chosen = {};
// What the page says now, drawn again when the language changes: the fields marked in red, and
// for each message box what draws its message.
let marked = [];
const shown = new Map();
// What runs: one at a time, as the server takes them. A save that finished stays here: the page is done with.
const running = { check: false, save: false, sample: false };

const $ = (id) => document.getElementById(id);
const t = (name, vars = {}) => (TEXT[lang][name] ?? TEXT.en[name] ?? name).replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? ''));

/**
 * Why something failed, in the page's words: the text of the code a report carries, with its
 * facts (an address, a log file, seconds). {why, raw}: `raw`, shown in a smaller line, is what
 * the service itself said, or for a code the page does not know the original text.
 */
function reason(group, report, raw = '') {
  if (group === 'service' && report?.problem && checkLabel(report.problem.kind)) {
    const why = checkText(report.problem, preset() === 'custom');
    return { why: t('checkWaiting', { why }) };
  }
  const name = `${group}-${report?.code}`;
  return Object.hasOwn(TEXT.en, name) ? { why: t(name, report), raw: report.reason } : { why: '', raw };
}

/** A message that says why, as lines in red: `name`'s text with the reason in it, then what is raw. */
function failed(name, { why, raw }, vars = {}) {
  return [[t(name, { ...vars, why }).trim(), 'bad'], raw ? [raw, 'raw'] : null];
}

// The server's answers that mean the page has ended; the others it knows are faults.
const PAGE_CODES = { busy: 'busy', code: 'ended', stopped: 'ended' };

/** A request that failed, as lines. An Error without `known` is not the server's: its text is shown. */
function errorLines(error) {
  if (!error.known) return [[t('error'), 'bad'], [error.message, 'raw']];
  return [[t(`page-${PAGE_CODES[error.message] ?? 'fault'}`), 'bad']];
}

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
  markProblems(marked);
  for (const draw of shown.values()) draw();
  if (state) {
    $('key').placeholder = state.saved.hasKey ? t('keySaved') : '';
    $('chatKey').placeholder = state.saved.hasKey ? t('keySaved') : '';
    $('embedKey').placeholder = state.saved.hasEmbedKey ? t('keySaved') : '';
    if (state.update) {
      $('update').hidden = false;
      const link = $('download');
      link.hidden = !state.update.url;
      if (state.update.url) {
        link.href = state.update.url;
        link.textContent = t('download', state.update);
        $('replace').textContent = t('permission') + ' ' + t(state.platform);
      } else {
        const message = t(state.update.from ? 'updated' : 'preparing', state.update);
        $('replace').textContent = message + ' ' + t('stopUpdates');
      }
    }
    renderApps();
    renderAutostart();
    renderUninstall();
  }
}

/** Draw a message into the box `id` and keep what draws it; `fix`: it points at the fields in red. */
function show(id, draw, { fix = false } = {}) {
  const drawn = () => draw($(id));
  drawn.fix = fix;
  shown.set(id, drawn);
  drawn();
}

/** The label of the Close button: the settings may be written from the moment a save is sent. */
function closeLabel(name) {
  $('close').dataset.t = name;
  $('close').textContent = t(name);
}

/** A running check or save keeps the server busy: what it would refuse is off until then. */
function showRunning() {
  const busy = closed || !state || running.check || running.save || running.sample;
  for (const id of ['check', 'uninstall', 'uninstallGo', 'sample']) $(id).disabled = busy;
  $('save').disabled = busy || Boolean(state?.transient);
}

async function api(route, body) {
  const options = { headers: { 'x-quotemem-setup': token } };
  if (body !== undefined) {
    options.method = 'POST';
    options.headers['content-type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const known = (code) => Object.assign(new Error(code), { known: true });
  const response = await fetch(route, options).catch(() => { throw known('stopped'); });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw known(data.error || 'internal');
  return data;
}

const preset = () => document.querySelector('input[name="preset"]:checked')?.value ?? 'fast';

function usesLocalModel() {
  return preset() === 'local' || (preset() === 'custom' && $('local').checked);
}

function form() {
  const value = (id) => $(id).value;
  return {
    preset: preset(), local: $('local').checked, key: value('key'), review: document.querySelector('input[name="review"]:checked')?.value,
    chatUrl: value('chatUrl'), chatModel: value('chatModel'), chatKey: value('chatKey'),
    structured: value('structured'), reasoning: value('reasoning'),
    embedUrl: value('embedUrl'), embedModel: value('embedModel'), embedKey: value('embedKey'),
  };
}

/** Another choice of models shows other fields: what was marked in red is not asked for now. */
function changePreset() {
  markProblems();
  showPreset();
}

function showPreset() {
  const custom = preset() === 'custom';
  $('custom').hidden = !custom;
  $('presetKey').hidden = custom;
  $('remoteEmbed').hidden = $('local').checked;
}

function markProblems(problems) {
  for (const node of document.querySelectorAll('.wrong')) node.classList.remove('wrong');
  for (const node of document.querySelectorAll('.why')) node.remove();
  marked = problems ?? [];
  if (marked.length === 0) {
    for (const [id, draw] of shown) {
      if (!draw.fix) continue;
      shown.delete(id);
      $(id).replaceChildren();
    }
  }
  for (const { field, code: why } of marked) {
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
      if (app.problem) {
        const { why, raw } = reason('app', { code: app.problemCode }, app.problem);
        box.append(el('div', { class: 'file', text: app.file }), el('p', { class: 'hint', text: t('problem', { why: why && lang === 'en' ? `${why} ` : why }) }));
        if (raw) box.append(el('p', { class: 'raw', text: raw }));
      } else box.append(el('p', { class: 'hint', text: t(app.missing ? 'missingWorkBuddy' : 'paste') }));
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

/** Show the result lines: `draw` gives them in the page's language, each a text or [text, class]. */
function say(draw, options) {
  show('result', (box) => box.replaceChildren(...draw().filter(Boolean).map((line) => {
    const [text, cls] = Array.isArray(line) ? line : [line, ''];
    return el('p', { class: cls, text });
  })), options);
}

function sayCheck(draw, { cls = '', raw = '', fix = false } = {}) {
  show('checkResult', (out) => {
    out.textContent = draw();
    out.className = cls;
    if (raw) out.append(el('small', { class: 'raw', text: raw }));
  }, { fix });
}

function checkLabel(kind) {
  if (Object.hasOwn(TEXT.en, 'check-' + kind)) return 'check-' + kind;
  return {
    key: 'checkKey', arrears: 'checkArrears', rate: 'checkRate',
    config: 'checkConfig', access: 'checkAccess', unavailable: 'checkUnavailable',
    runtime: 'checkRuntime',
  }[kind];
}

/** What a failed check says: the kind's text, then the model and the provider's code. */
function checkText({ kind, model, what, pattern }, custom) {
  if (what === 'timeout') return t('checkTimeout');
  const part = { chat: 'CHAT', embedding: 'EMBED', judge: 'JUDGE' }[model];
  const label = kind === 'key' && custom ? 'checkCustomKey' : checkLabel(kind);
  const name = t(label ?? 'checkOther', { pattern, setting: `QUOTEMEM_${part}_MODEL_PATTERN` });
  if (kind === 'runtime') return name;
  const role = { chat: 'checkChat', embedding: 'checkEmbedding', judge: 'checkJudge' }[model];
  const at = [role ? t(role) : null, what].filter(Boolean).join(', ');
  return at ? `${name} (${at})` : name;
}

/** How far a download is ({name, source, received, size, rate, retryIn}), in the page's words. */
function downloadText({ name, source, received, size, rate, retryIn }) {
  if (received >= size) return t('downloaded', { name });
  const mb = (bytes) => (bytes / 1e6).toFixed(1);
  const facts = { name, source, have: mb(received), size: mb(size), percent: Math.floor((100 * received) / size) };
  if (retryIn !== null) return t('downloadStopped', { ...facts, wait: Math.ceil(retryIn) });
  if (!rate) return t('downloading', facts);
  const left = (size - received) / rate;
  return t('downloadingAt', {
    ...facts, speed: (rate / 1e6).toFixed(rate < 1e6 ? 2 : 1),
    left: left < 90 ? t('seconds', { n: Math.max(1, Math.round(left)) }) : t('minutes', { n: Math.round(left / 60) }),
  });
}

/**
 * Show opening or download progress until the caller finishes.
 */
function followProgress(id, tell, fallback = 'localWait') {
  const box = $(id);
  let on = true;
  box.setAttribute('aria-busy', 'true');
  const look = async () => {
    const { download, opening } = await api('/api/progress').catch(() => ({}));
    if (!on) return;
    tell(() => opening?.[lang] ||
      (download && fallback === 'localWait' ? downloadText(download) : t(fallback)));
    setTimeout(() => { if (on) look(); }, 1000);
  };
  look();
  return () => {
    on = false;
    box.setAttribute('aria-busy', 'false');
  };
}

async function visitSample() {
  const tell = (name) => show('sampleStatus', (box) => {
    box.textContent = name ? t(name) : '';
    box.className = name && name !== 'sampleOpening' ? 'bad' : '';
  });
  // Open on the click so the browser keeps the setup form and allows the new window.
  const page = window.open('about:blank', '_blank');
  if (!page) return tell('sampleBlocked');
  page.opener = null;
  page.document.documentElement.lang = document.documentElement.lang;
  page.document.title = t('sampleTitle');
  page.document.head.append(el('link', {
    rel: 'stylesheet', href: location.origin + '/setup.css',
  }));
  page.document.body.append(el('main', {
    role: 'status', class: 'sample-wait', text: t('sampleOpening'),
  }));
  running.sample = true;
  showRunning();
  tell('sampleOpening');
  try {
    const { url } = await api('/api/sample', {});
    if (!closed && !page.closed) page.location.replace(url + '&from=setup&lang=' + lang);
    tell(null);
  } catch (error) {
    page.close();
    if (!closed) tell(error.message === 'stopped' ? 'page-ended' : 'sampleFailed');
  } finally {
    running.sample = false;
    showRunning();
  }
}

async function check() {
  const local = usesLocalModel();
  sayCheck(() => t(local ? 'localWait' : 'checking'));
  const ended = local ? followProgress('checkResult', (draw) => sayCheck(draw)) : () => {};
  running.check = true;
  showRunning();
  try {
    const submitted = form();
    const result = await api('/api/check', { form: submitted }).finally(ended);
    markProblems(result.problems);
    if (result.problems) sayCheck(() => t('fix'), { cls: 'bad', fix: true });
    else if (result.ok) sayCheck(() => t('checkOk'), { cls: 'good' });
    else {
      // These kinds do not tell why; the check's own words do.
      const detail = !checkLabel(result.kind) || ['config', 'unavailable'].includes(result.kind);
      const raw = detail && result.what !== 'timeout' ? result.detail : '';
      sayCheck(() => checkText(result, submitted.preset === 'custom'), { cls: 'bad', raw });
    }
  } catch (error) {
    sayCheck(() => (closed ? '' : errorLines(error)[0][0]), { cls: 'bad', raw: closed ? '' : errorLines(error)[1]?.[0] });
  } finally {
    running.check = false;
    showRunning();
  }
}

async function save() {
  const before = $('close').dataset.t;
  running.save = true;
  showRunning();
  closeLabel('closeSaved');
  const local = usesLocalModel();
  say(() => [t(local ? 'localWait' : 'saving')]);
  const ended = followProgress('result', (draw) => say(() => [draw()]),
    local ? 'localWait' : 'saving');
  try {
    const body = { form: form(), apps: appChoices() };
    if (state.autostart.supported) body.autostart = $('autostart').checked;
    const result = await api('/api/save', body).finally(ended);
    markProblems(result.problems);
    if (!result.ok && !result.saved) {
      closeLabel(before); // nothing was written
      say(() => [[t(result.transient ? 'transient' : 'fix'), 'bad']], { fix: !result.transient });
      running.save = false;
      return;
    }
    const started = result.ok && result.service.code === 0;
    say(() => [...savedLines(result), started ? t('opening') : null]);
    if (!started) {
      running.save = false;
      return;
    }
    const stop = followProgress('result',
      (draw) => say(() => [...savedLines(result), draw()]), 'opening');
    const opened = await api('/api/open', {}).catch((error) => ({ code: 1, error })).finally(stop);
    if (opened.code !== 0) {
      if (closed) return;
      // The settings are saved and the service runs: the page stays usable, and says how to open the console.
      const next = state.autostart.supported ? 'openNextApp' : 'openNext'; // the desktop app has no command
      say(() => [...savedLines(result), ...openFailed(opened), t(next)]);
      running.save = false;
      return;
    }
    say(() => [...savedLines(result), t('done')]);
    for (const node of document.querySelectorAll('input, select, button')) node.disabled = true;
  } catch (error) {
    if (closed) return;
    say(() => errorLines(error));
    running.save = false;
  } finally {
    if (!running.save) showRunning();
  }
}

/** Why the console did not open: the service's report, or the request that failed. */
function openFailed({ reason: report, message, error }) {
  if (!error) return failed('openFailed', reason('service', report, message));
  const [[why], raw] = errorLines(error);
  return failed('openFailed', { why, raw: raw?.[0] });
}

/** What a save did, in the page's language; what failed is in red. */
function savedLines(result) {
  const lines = [t('saved', { file: result.envFile })];
  const next = [];
  for (const app of result.apps) {
    if (app.done === 'connected') {
      lines.push(t('appConnected', { name: app.name }));
      next.push(t({ workbuddy: 'nextWorkBuddy', 'claude-desktop': 'nextClaude', cursor: 'nextCursor' }[app.tool]));
    } else if (app.done === 'removed') lines.push(t('appRemoved', { name: app.name }));
    else {
      const name = app.code === 'incomplete' ? 'appIncomplete' : 'appFailed';
      lines.push(...failed(name, reason('app', app, app.lines.join(' ')), { name: app.name }));
    }
  }
  if (result.autostart) {
    const { ok, message } = result.autostart;
    const { why, raw } = reason('autostart', result.autostart, message);
    if (why) lines.push([why, ok ? '' : 'bad']);
    else lines.push(ok ? null : [t('autostartFailed'), 'bad'], [raw, 'raw']);
  }
  if (result.modelsStay) lines.push([t('modelsStay'), 'bad']);
  if (result.budgetGone) lines.push([t('budgetGone'), 'bad']);
  if (result.service.code === 0) lines.push(t('running'));
  else {
    const why = reason('service', result.service.reason, result.service.message);
    if (result.service.reason?.problem && !why.raw) lines.push([why.why, 'bad']);
    else lines.push(...failed('notRunning', why));
  }
  return [...lines, ...next];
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

function showUninstall(draw, detail = null) {
  show('uninstallResult', (box) => {
    const out = draw().filter(Boolean).map(([text, cls]) => el('p', { class: cls ?? '', text }));
    if (detail) out.push(el('pre', { text: detail }));
    box.replaceChildren(...out);
  });
}

const STEP_TEXT = { autostart: 'stepAutostart', apps: 'stepApps', service: 'stepService', runtime: 'stepRuntime', workers: 'stepWorkers' };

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
      why: report.left.some((item) => item.why === 'not-writable') ? t('whyNotWritable') : '',
    }), 'bad'], ...report.left.filter((item) => item.why !== 'not-writable').map((item) => [item.why, 'raw']));
  } else lines.push([t('uninstalled', folders), 'good']);
  if (kept.length > 0) lines.push([t('uninstallKept', { items: kept.map((item) => `${name(item)} (${item.kept})`).join('; ') })]);
  if (report.notes.includes('settings-elsewhere')) lines.push([t('uninstallSettingsElsewhere')]);
  return lines;
}

async function uninstall() {
  const box = state.uninstall;
  $('uninstallConfirm').hidden = true;
  const unlock = lockPage();
  showUninstall(() => [[t('uninstalling')]]);
  try {
    const result = await api('/api/uninstall', { confirm: true });
    if (box.kind === 'exe') {
      if (result.handedOff) showUninstall(() => [[t('uninstallHandedOff', { folder: result.folder, settings: box.settingsDir, data: box.dataDir })]]);
      else {
        showUninstall(() => [[t('uninstallNotStarted', { folder: result.folder }), 'bad']]);
        unlock();
      }
      return;
    }
    // Uninstalled: the page's server has stopped, so the page stays as it is (every control off).
    const failedLines = result.steps.filter((item) => !item.ok).flatMap((item) => item.lines);
    showUninstall(() => reportLines(result), result.code === 1 ? failedLines.join('\n') : null);
    if (result.code === 1) unlock();
  } catch (error) {
    showUninstall(() => errorLines(error));
    unlock();
  }
}

async function load() {
  translate();
  if (!token) {
    show('fatal', (box) => { box.textContent = t('page-ended'); });
    $('fatal').hidden = false;
    showRunning();
    return;
  }
  try {
    state = await api('/api/state');
    token = state.session;
  } catch (error) {
    show('fatal', (box) => { box.textContent = errorLines(error).map(([text]) => text).join(' '); });
    $('fatal').hidden = false;
    showRunning();
    return;
  }
  if (state.transient) {
    show('fatal', (box) => { box.textContent = t('transient'); });
    $('fatal').hidden = false;
    showRunning();
  }
  const saved = state.saved;
  $('local').checked = saved.local === true;
  $('local').addEventListener('change', changePreset);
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
    $('embedModel').value = saved.embedModel;
  }
  for (const option of $('review').elements) option.checked = option.value === saved.review;
  $('review').disabled = saved.reviewFixed;
  $('reviewFixed').hidden = !saved.reviewFixed;
  loadAutostart();
  showPreset();
  translate();
  showRunning();
}

document.addEventListener('DOMContentLoaded', () => {
  for (const radio of document.querySelectorAll('input[name="preset"]')) radio.addEventListener('change', changePreset);
  $('lang').addEventListener('click', () => {
    lang = lang === 'zh' ? 'en' : 'zh';
    translate();
  });
  $('sample').addEventListener('click', visitSample);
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
    closed = true; // a check or save that still runs loses its answer
    try { await api('/api/close', {}); } catch { /* already stopped */ }
    for (const node of document.querySelectorAll('input, select, button')) node.disabled = true;
    say(() => [t('closed')]);
  });
  load();
});
