#!/usr/bin/env python3
"""Drop a flea at the captured cursor position for Orbit to collect."""
import argparse,json,math,os,pathlib,socket,subprocess,sys,time
WINDOWS=sys.platform=='win32'

def endpoint():
    return pathlib.Path(os.environ.get('XDG_RUNTIME_DIR') or os.environ.get('XDG_STATE_HOME') or pathlib.Path.home()/'.local/state')/'orbit-agent-pet-control.sock'

def control_file():
    sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'src'))
    from orbit import host
    return host.state_home()/'agent-pet'/'control.json'

def windows_cursor():
    import ctypes
    from ctypes import wintypes
    user32=ctypes.WinDLL('user32',use_last_error=True)
    user32.SetProcessDPIAware.argtypes=[];user32.SetProcessDPIAware.restype=wintypes.BOOL
    user32.GetCursorPos.argtypes=[ctypes.POINTER(wintypes.POINT)];user32.GetCursorPos.restype=wintypes.BOOL
    # Orbit keeps GTK's system DPI awareness, so read the cursor in the same coordinate space.
    user32.SetProcessDPIAware();point=wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):raise ctypes.WinError(ctypes.get_last_error())
    return point.x,point.y

def send(message):
    """Return Orbit's reply. Windows has no AF_UNIX, so Orbit listens on loopback TCP and checks a token there."""
    if not WINDOWS:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(2);client.connect(str(endpoint()))
            client.sendall((json.dumps(message)+'\n').encode());return client.recv(128).strip()
    control=json.loads(control_file().read_text(encoding='utf-8'))
    with socket.create_connection(('127.0.0.1',int(control['port'])),timeout=2) as client:
        client.sendall((json.dumps({**message,'token':control['token']})+'\n').encode());return client.recv(128).strip()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('x',nargs='?',type=float);parser.add_argument('y',nargs='?',type=float)
    args=parser.parse_args()
    if (args.x is None)!=(args.y is None):parser.error('Supply both x and y, or neither')
    if args.x is None:
        try:
            if WINDOWS:args.x,args.y=windows_cursor()
            else:point=json.loads(subprocess.check_output(['hyprctl','-j','cursorpos'],text=True,timeout=2));args.x,args.y=point['x'],point['y']
        except (OSError,ValueError,KeyError,subprocess.SubprocessError):parser.exit(1,'Could not read the cursor position.\n' if WINDOWS else 'Could not read the Hyprland cursor.\n')
    if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (args.x,args.y)):parser.error('Cursor coordinates must be finite')
    try:
        if send({'type':'summon','x':args.x,'y':args.y,'time':time.time()*1000})!=b'ok':parser.exit(1,'Orbit could not move the pet.\n')
    except (OSError,ValueError,KeyError,TypeError):parser.exit(1,'Orbit is not running. Start Orbit, then try the shortcut again.\n')
if __name__=='__main__':main()
