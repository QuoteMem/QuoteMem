// QuoteMem tray host for macOS: osascript -l JavaScript macos.js
//
// A thin view started by the QuoteMem service: a menu bar item with the icon, tooltip and
// menu the service sends; it reports the chosen item. JSON lines, UTF-8, on standard input
// (from the service) and standard output (to it):
//   in:  {"op":"set",...}  {"op":"notify",...}  {"op":"launch","argv":[...]}  {"op":"quit"}
//   out: {"event":"ready"} {"event":"activate"} {"event":"menu","id":...}
//        {"event":"closed"} {"event":"error","message":...}
// The default item ("open") reports "activate". The host exits when its input closes.

ObjC.import('Cocoa');

const ACCESSORY_POLICY = 1; // NSApplicationActivationPolicyAccessory
const VARIABLE_LENGTH = -1; // NSVariableStatusItemLength
const ICON_POINTS = 18;
const UTF8 = 4; // NSUTF8StringEncoding

const app = $.NSApplication.sharedApplication;
const stdout = $.NSFileHandle.fileHandleWithStandardOutput;
const stdin = $.NSFileHandle.fileHandleWithStandardInput;
const newline = $('\n').dataUsingEncoding(UTF8);
let pending = $.NSMutableData.data;
let statusItem = null;
let iconPath = '';
let quitting = false;

function send(payload) {
  try {
    stdout.writeData($(JSON.stringify(payload) + '\n').dataUsingEncoding(UTF8));
  } catch (error) {
    // The service is gone: nothing to tell.
  }
}

function sendError(message) {
  send({ event: 'error', message: String(message).slice(0, 300) });
}

function loadImage(path) {
  const size = { width: ICON_POINTS, height: ICON_POINTS };
  const image = $.NSImage.alloc.initWithSize(size);
  const paths = [path, path.replace(/\.png$/, '@2x.png')];
  let found = false;
  for (const candidate of paths) {
    if (!$.NSFileManager.defaultManager.fileExistsAtPath($(candidate))) continue;
    const rep = $.NSImageRep.imageRepWithContentsOfFile($(candidate));
    if (rep.isNil()) continue;
    rep.setSize(size);
    image.addRepresentation(rep);
    found = true;
  }
  if (!found) return null;
  image.setTemplate(true);
  return image;
}

function itemFor(entry) {
  if (entry.sep) return $.NSMenuItem.separatorItem;
  const item = $.NSMenuItem.alloc.initWithTitleActionKeyEquivalent(
    $(String(entry.label || '')), 'menuClicked:', $(''));
  item.setTarget(target);
  item.setRepresentedObject($(String(entry.id || '')));
  item.setEnabled(entry.enabled !== false);
  return item;
}

function applySet(op) {
  if (statusItem === null) {
    statusItem = $.NSStatusBar.systemStatusBar.statusItemWithLength(VARIABLE_LENGTH);
  }
  const button = statusItem.button;
  if (op.icon && op.icon !== iconPath) {
    const image = loadImage(String(op.icon));
    if (image !== null) {
      button.setImage(image);
      iconPath = op.icon;
    } else {
      sendError('icon not found');
    }
  }
  if (iconPath === '') button.setTitle($('QM'));
  button.setToolTip($(String(op.tooltip || '')));
  if (Array.isArray(op.menu)) {
    const menu = $.NSMenu.alloc.initWithTitle($('QuoteMem'));
    menu.setAutoenablesItems(false);
    for (const entry of op.menu) {
      if (entry && typeof entry === 'object') menu.addItem(itemFor(entry));
    }
    statusItem.setMenu(menu);
  }
}

function notify(op) {
  const current = Application.currentApplication();
  current.includeStandardAdditions = true;
  current.displayNotification(String(op.text || ''), { withTitle: String(op.title || 'QuoteMem') });
}

function launch(argv) {
  if (!Array.isArray(argv) || argv.length === 0) return;
  const program = String(argv[0]);
  if (!$.NSFileManager.defaultManager.isExecutableFileAtPath($(program))) {
    sendError('launch failed: not an executable path');
    return;
  }
  const task = $.NSTask.alloc.init;
  task.setLaunchPath($(program));
  task.setArguments($(argv.slice(1).map(String)));
  const nothing = $.NSFileHandle.fileHandleWithNullDevice;
  task.setStandardInput(nothing);
  task.setStandardOutput(nothing);
  task.setStandardError(nothing);
  task.launch;
}

function quit() {
  if (quitting) return;
  quitting = true;
  if (statusItem !== null) $.NSStatusBar.systemStatusBar.removeStatusItem(statusItem);
  send({ event: 'closed' });
  app.terminate(null);
}

function handle(line) {
  let op;
  try {
    op = JSON.parse(line);
  } catch (error) {
    sendError('unreadable line');
    return;
  }
  if (!op || typeof op !== 'object') return;
  try {
    if (op.op === 'set') applySet(op);
    else if (op.op === 'notify') notify(op);
    else if (op.op === 'launch') launch(op.argv);
    else if (op.op === 'quit') quit();
  } catch (error) {
    sendError(String(op.op) + ' failed: ' + error);
  }
}

function takeLines() {
  // Split on newline bytes, so a character cut between two reads is never decoded alone.
  // The bridge returns NSUInteger values as strings: compare them as numbers.
  for (;;) {
    const total = Number(pending.length);
    const range = pending.rangeOfDataOptionsRange(newline, 0, { location: 0, length: total });
    const at = Number(range.location);
    if (Number(range.length) === 0 || !(at < total)) return;
    const lineData = pending.subdataWithRange({ location: 0, length: at });
    const rest = pending.subdataWithRange({ location: at + 1, length: total - at - 1 });
    pending = $.NSMutableData.dataWithData(rest);
    const text = $.NSString.alloc.initWithDataEncoding(lineData, UTF8);
    const line = text.isNil() ? '' : ObjC.unwrap(text).trim();
    if (line) handle(line);
    if (quitting) return;
  }
}

ObjC.registerSubclass({
  name: 'QuoteMemTrayTarget',
  methods: {
    'menuClicked:': {
      types: ['void', ['id']],
      implementation: function (sender) {
        try {
          const id = ObjC.unwrap(sender.representedObject);
          if (id === 'open') send({ event: 'activate' });
          else send({ event: 'menu', id: id });
        } catch (error) {
          sendError(error);
        }
      },
    },
    'stdinRead:': {
      types: ['void', ['id']],
      implementation: function (notification) {
        try {
          const data = notification.userInfo.objectForKey($('NSFileHandleNotificationDataItem'));
          if (data.isNil() || Number(data.length) === 0) {
            quit();
            return;
          }
          pending.appendData(data);
          takeLines();
          if (!quitting) stdin.readInBackgroundAndNotify;
        } catch (error) {
          sendError(error);
          quit();
        }
      },
    },
  },
});

const target = $.QuoteMemTrayTarget.alloc.init;

function run() {
  app.setActivationPolicy(ACCESSORY_POLICY);
  $.NSNotificationCenter.defaultCenter.addObserverSelectorNameObject(
    target, 'stdinRead:', $('NSFileHandleReadCompletionNotification'), stdin);
  stdin.readInBackgroundAndNotify;
  send({ event: 'ready' });
  app.run;
}
