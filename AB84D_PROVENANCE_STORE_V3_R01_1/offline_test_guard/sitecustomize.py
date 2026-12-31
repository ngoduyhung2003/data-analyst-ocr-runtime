import sys, pathlib, os, ipaddress
def audit(event,args):
    if event in ('socket.connect','socket.getaddrinfo'):
        addr=args[1] if event=='socket.connect' else args[0]
        host=addr[0] if isinstance(addr,tuple) else addr
        if event=='socket.connect' and isinstance(addr,str): return # Unix domain socket
        if host in ('localhost',None): return
        try:
            if ipaddress.ip_address(host).is_loopback: return
        except (ValueError,TypeError): pass
        raise PermissionError('OFFLINE_GUARD_EXTERNAL_NETWORK')
    if event=='subprocess.Popen':
        exe=str(args[0]).lower()
        cmd=str(args[1]).lower() if len(args)>1 else ''
        if 'agentapi' in exe or 'agentapi' in cmd: raise PermissionError('OFFLINE_GUARD_AGENTAPI')
sys.addaudithook(audit)
