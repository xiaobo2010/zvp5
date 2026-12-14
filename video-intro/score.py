#!/usr/bin/env python3
"""Fixed-seed original procedural 90s score; standard library only."""
import math,os,random,struct,wave
SR,N=48000,90
def hz(m): return 440*2**((m-69)/12)
def saw(x): return 2*(x-math.floor(x+.5))
def tri(x): return 1-4*abs(x-math.floor(x+.5))
def render(out):
 r=random.Random(0x5A17D09); noise=[r.uniform(-1,1) for _ in range(4096)]; dl=[0.]*4096;dr=[0.]*4096;wp=0;peak=0
 with wave.open(out,'wb') as w:
  w.setnchannels(2);w.setsampwidth(2);w.setframerate(SR)
  for base in range(0,SR*N,SR):
   block=[]
   for j in range(SR):
    t=(base+j)/SR
    if t<24: sec,bt,root=0,60/72,38
    elif t<44: sec,bt,root=1,60/96,50
    elif t<66: sec,bt,root=2,60/120,46
    else: sec,bt,root=3,60/150,38
    b=t/bt; ph=b%1; l=rch=0.; motif=(0,7,5,2)[int(b)%4]; e=math.exp(-ph*5)*.55
    l+=e*math.sin(2*math.pi*hz(root+motif)*t);rch+=e*math.sin(2*math.pi*hz(root+motif)*t+.025)
    if sec==0:
     a=.48+.52*min(1,t/24)
     for sm,amp,pan in ((0,.20,-.22),(7,.16,.22),(12,.13,0)):
      q=math.sin(2*math.pi*hz(root+sm)*t)+.35*math.sin(2*math.pi*hz(root+sm+12)*t);l+=a*amp*q*(1-pan*.35);rch+=a*amp*q*(1+pan*.35)
     l+=a*.16*(saw(hz(root+19)*t)+saw(hz(root+24)*t));rch+=a*.16*(saw(hz(root+19)*t+.01)+saw(hz(root+24)*t+.01))
     # Organ fifths, bowed upward string layers, and bar-line brass attacks.
     l+=a*.12*math.sin(2*math.pi*hz(root-12)*t);rch+=a*.12*math.sin(2*math.pi*hz(root-12)*t+.01)
     up=(int(b)%8)/7; l+=a*.11*up*math.sin(2*math.pi*hz(root+12+int(b)%8)*t);rch+=a*.11*up*math.sin(2*math.pi*hz(root+12+int(b)%8)*t+.02)
     brass=math.exp(-((ph)/.09)**2);l+=brass*.24*saw(hz(root+12)*t);rch+=brass*.24*saw(hz(root+12)*t+.02)
    elif sec==1:
     ch=(0,4,7,11)[int(b/4)%4]
     for k,sm in enumerate((ch,ch+7,ch+12)):
      q=math.exp(-((b*2-k*.27)%2)*7);tone=math.sin(2*math.pi*hz(root+sm+12)*t)+.25*math.sin(2*math.pi*hz(root+sm+24)*t);l+=q*.27*tone*(1-.12*k);rch+=q*.27*tone*(1+.12*k)
     l+=math.exp(-((ph-.25)/.035)**2)*.18*math.sin(2*math.pi*hz(root+24)*t);rch+=math.exp(-((ph-.75)/.035)**2)*.18*math.sin(2*math.pi*hz(root+31)*t)
     # inharmonic FM-like glass strike and point-to-point stereo landing
     g=math.exp(-((ph-.5)/.045)**2);car=hz(root+36);mod=math.sin(2*math.pi*hz(root+48)*t)*7
     l+=g*.16*math.sin(2*math.pi*(car+mod)*t);rch+=g*.16*math.sin(2*math.pi*(car-mod)*t)
    elif sec==2:
     a=min(1,max(0,(t-44)/7));ch=(0,3,7,10)[int(b/4)%4]
     for sm in (ch,ch+12,ch+19): l+=a*.16*sum(saw(hz(root+sm+d)*t) for d in (-.08,0,.08))/3;rch+=a*.16*saw(hz(root+sm+.08)*t+.01)
     ar=(0,7,12,15)[int(b*4)%4];q=math.exp(-(b*4%1)*8);l+=a*.2*q*tri(hz(root+ar+24)*t);rch+=a*.2*q*tri(hz(root+ar+24)*t+.01);l+=a*.1*q*saw(hz(root+ar+31)*t);rch+=a*.1*q*saw(hz(root+ar+31)*t+.01)
     sub=math.sin(2*math.pi*hz(root-12)*t)*(.2+.15*a);l+=sub;rch+=sub
    else:
     a=min(1,max(0,(t-66)/6));riff=(0,0,3,5,0,0,7,5)[int(b*2)%8]
     for d in (-.12,0,.12):
      l+=a*.18*(saw(hz(root+riff+12+d)*t)+.35*saw(hz(root+riff+24+d)*t));rch+=a*.18*(saw(hz(root+riff+12-d)*t)+.35*saw(hz(root+riff+24-d)*t))
     bass=math.sin(2*math.pi*hz(root-12+riff)*t)+.25*saw(hz(root+riff)*t);l+=a*.28*bass;rch+=a*.28*bass
     kick=math.exp(-(b%1)*16);sn=math.exp(-((b%1)-.5)**2*180);k=2*math.pi*(58+75*math.exp(-(b%1)*25));l+=kick*.34*math.sin(k*t)+sn*.2*noise[(base+j)%4096];rch+=kick*.34*math.sin(k*t)+sn*.2*noise[(base+j+113)%4096]
    if t>=88:
     q=min(1,max(0,(t-88)/.7));l*=1-q;rch*=1-q;z=math.exp(-(t-88)*.8)*.3;l+=z*math.sin(2*math.pi*hz(38)*t);rch+=z*math.sin(2*math.pi*hz(38)*t+.02)
    dl[wp]=l;dr[wp]=rch;l+=dl[(wp-733)%4096]*.1+dr[(wp-1163)%4096]*.055;rch+=dr[(wp-733)%4096]*.1+dl[(wp-1163)%4096]*.055;wp=(wp+1)%4096;l=math.tanh(l*.92);rch=math.tanh(rch*.92);peak=max(peak,abs(l),abs(rch));block.append((l,rch))
   s=10**(-1/20)/max(peak,1e-9);w.writeframes(b''.join(struct.pack('<hh',int(max(-1,min(1,l*s))*32767),int(max(-1,min(1,r*s))*32767)) for l,r in block))
 print('wrote',out,'90.000s, peak <= -1dBFS')
if __name__=='__main__': render(os.environ.get('AUDIO','score.wav'))
