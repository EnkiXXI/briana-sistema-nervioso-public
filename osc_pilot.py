"""Read three local VRChat OSC messages. Diagnostic only. Never forward or move."""
import argparse, socket, struct, time

NAMES = {('/avatar/parameters/SNAPilot_'+s).encode():s for s in ('Head','LeftHand','RightHand')}

def parse(raw):
    address, sep, _ = raw.partition(b'\0')
    if not sep or address not in NAMES:
        return None
    start = (len(address)+4)//4*4
    data = raw[start:]
    if data in (b',T\0\0',b',F\0\0'):
        return NAMES[address], data[1:2]==b'T'
    if len(data)==8 and data[:4] in (b',i\0\0',b',f\0\0'):
        value = struct.unpack('>'+chr(data[1]),data[4:])[0]
        if value in (0,1):
            return NAMES[address],bool(value)
    return None

if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('--port',type=int,default=9001)
    port=args.parse_args().port
    if not 1024<=port<=65535:args.error('Invalid port')
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.bind(('127.0.0.1',port))
        print('OSC local. Solo cambios del piloto. Ctrl+C para cerrar.')
        try:
            while True:
                result=parse(sock.recvfrom(65535)[0])
                if result:print(time.strftime('%H:%M:%S'),*result,flush=True)
        except KeyboardInterrupt:pass

