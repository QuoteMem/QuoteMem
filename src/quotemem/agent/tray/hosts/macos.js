// QuoteMem tray host for macOS: osascript -l JavaScript macos.js
//
// A thin view started by the QuoteMem service: a menu bar item with the icon, tooltip and
// menu the service sends; it reports clicks and the chosen item. JSON lines, UTF-8, on
// standard input (from the service) and standard output (to it):
//   in:  {"op":"set",...}  {"op":"notify",...}  {"op":"launch","argv":[...]}  {"op":"quit"}
//   out: {"event":"ready"} {"event":"activate"} {"event":"menu","id":...}
//        {"event":"closed"} {"event":"error","message":...}
// As with other menu bar icons, a click on the icon opens the console ("activate") and a
// right click or a Control-click shows the menu. The menu is not attached to the item, or
// every click would open it: it is attached only while a click shows it. A press that is
// not a fresh mouse click (the keyboard, VoiceOver) shows the menu too, so it stays
// reachable without a mouse; its first item, "open", reports "activate" as well. The host
// exits when its input closes.

ObjC.import('Cocoa');

const ACCESSORY_POLICY = 1; // NSApplicationActivationPolicyAccessory
const VARIABLE_LENGTH = -1; // NSVariableStatusItemLength
const ICON_POINTS = 18;
const UTF8 = 4; // NSUTF8StringEncoding
const LEFT_MOUSE_UP = 2; // NSEventTypeLeftMouseUp
const RIGHT_MOUSE_UP = 4; // NSEventTypeRightMouseUp
const CLICK_MASK = (1 << LEFT_MOUSE_UP) | (1 << RIGHT_MOUSE_UP); // NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp
const CONTROL_KEY = 1 << 18; // NSEventModifierFlagControl
const FRESH_SECONDS = 1; // a mouse event older than this is not the click being handled

const app = $.NSApplication.sharedApplication;
const stdout = $.NSFileHandle.fileHandleWithStandardOutput;
const stdin = $.NSFileHandle.fileHandleWithStandardInput;
const newline = $('\n').dataUsingEncoding(UTF8);
let pending = $.NSMutableData.data;
let statusItem = null;
let menu = null; // the menu the service sent; attached to the item only while it shows
let showingMenu = false;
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
    statusItem.button.setTarget(target);
    statusItem.button.setAction('iconClicked:');
    statusItem.button.sendActionOn(CLICK_MASK);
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
    const next = $.NSMenu.alloc.initWithTitle($('QuoteMem'));
    next.setAutoenablesItems(false);
    for (const entry of op.menu) {
      if (entry && typeof entry === 'object') next.addItem(itemFor(entry));
    }
    menu = next;
  }
}

// Whether a click on the icon opens the console: a fresh left mouse up without the Control
// key. A right click, a Control-click, and a press from the keyboard or VoiceOver (no
// fresh mouse event) show the menu. The bridge returns NSUInteger values as strings.
function opensConsole() {
  const event = app.currentEvent;
  if (event.isNil()) return false;
  const age = Number($.NSProcessInfo.processInfo.systemUptime) - Number(event.timestamp);
  if (!(age >= 0 && age < FRESH_SECONDS)) return false;
  if (Number(event.type) !== LEFT_MOUSE_UP) return false;
  return Math.floor(Number(event.modifierFlags) / CONTROL_KEY) % 2 === 0;
}

// Show the menu under the icon, highlighted as a menu bar menu: attach it, click the
// button (the click tracks the menu and returns once it closes), then detach it again so
// that the next click reaches iconClicked:. A JavaScript null reaches Objective-C as
// NSNull, which setMenu: rejects; $() is nil.
function showMenu() {
  if (statusItem === null || menu === null || showingMenu) return;
  showingMenu = true;
  try {
    statusItem.setMenu(menu);
    statusItem.button.performClick($());
  } finally {
    statusItem.setMenu($());
    showingMenu = false;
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
    'iconClicked:': {
      types: ['void', ['id']],
      implementation: function (sender) {
        try {
          if (showingMenu) return;
          if (opensConsole()) send({ event: 'activate' });
          else showMenu();
        } catch (error) {
          sendError(error);
        }
      },
    },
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
