import json,glob,os
B=os.environ.get('CIM_OUT','/home/claude/build');DEST=os.environ.get('CIM_STANDALONE','/home/claude/Crop-Insurance-Master-Database.html')
s=open(B+'/index.html').read()
y=open(B+'/yields.json').read();d=open(B+'/districts.json').read();pj=open(B+'/plans.json').read();sm=open(B+'/sob/meta.json').read()
blob=('{"y":'+y+',"d":'+d+',"p":'+pj+',"sm":'+sm+'}').replace('</','<\\/')
emb=''.join(f'<script type="text/plain" id="sob-{os.path.basename(f)[4:6]}">{open(f).read()}</script>\n' for f in sorted(glob.glob(B+'/sob/sob_*.txt')))
geo=open(B+'/geo.json').read()
emb+=f'<script type="application/json" id="geo-data">{geo}</script>\n'
nw=open(B+'/news.json').read().replace('</','<\\/')
emb+=f'<script type="application/json" id="news-data">{nw}</script>\n'
ey=open(B+'/ecy.json').read().replace('</','<\\/')
emb+=f'<script type="application/json" id="ecy-data">{ey}</script>\n'
nx=open(B+'/nass.json').read().replace('</','<\\/')
emb+=f'<script type="application/json" id="nass-data">{nx}</script>\n'
cl=open(B+'/col.txt').read()
emb+=f'<script type="text/plain" id="col-data">{cl}</script>\n'
se=open(B+'/sea.json').read().replace('</','<\\/')
emb+=f'<script type="application/json" id="sea-data">{se}</script>\n'
ia=open(B+'/iasum.json').read().replace('</','<\\/')
emb+=f'<script type="application/json" id="iasum-data">{ia}</script>\n'
for fid,fn in [('agg-data','agg.json'),('dq-data','dq.json'),('rel-data','release.json')]:
  if os.path.exists(B+'/'+fn):emb+=f'<script type="application/json" id="{fid}">'+open(B+'/'+fn).read().replace('</','<\\/')+'</script>\n'
out=s.replace('<script src="https://cdnjs','<script type="application/json" id="bundled">'+blob+'</script>\n'+emb+'<script src="https://cdnjs',1)
open(DEST,'w').write(out);print(len(out)/1e6,'MB')
