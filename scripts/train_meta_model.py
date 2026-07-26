import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, sys, pickle, warnings
warnings.filterwarnings("ignore")
ROOT = r"D:\TRIYX Group\Projects\Trading Bots\Goldex_Telegram_Edition"
sys.path.insert(0, os.path.join(ROOT, "engine"))
import numpy as np, pandas as pd
from framework import data, features
import strategies  # noqa
from framework.registry import get_registry
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
REG=get_registry(); DS=os.path.join(ROOT,"engine","datasets")

# all 12 symbols (broker file -> logical sym label used as feature)
BOOK={"xauusd":("gold",0.30),"US100Cash":("nas100",2.0),"US500Cash":("sp500",0.6),
      "US30Cash":("dow",3.0),"GER40Cash":("dax",1.5),"EURUSD":("eurusd",0.00010),
      "GBPUSD":("gbpusd",0.00014),"USDJPY":("usdjpy",0.014),"GBPJPY":("gbpjpy",0.020),
      "EURJPY":("eurjpy",0.016),"AUDUSD":("audusd",0.00012),"USDCAD":("usdcad",0.00014)}
INDEX=["bos_continuation","fair_value_gap","asian_range_breakout","vwap_volume_continuation",
       "ema20_reclaim_scalp","trend_pullback","tick_volume_confirmation","tick_volume_expansion",
       "rsi_pullback_trend","mss_momentum","vwap_continuation","orb_london"]
FX=["range_reversal","vwap_reversion","round_number_reversal","momentum_exhaustion_fade",
    "orb_failure","vwap_rejection_scalp","bos_continuation","fair_value_gap","trend_pullback",
    "ny_reversal","deep_pullback_recovery"]
FXSET={"eurusd","gbpusd","usdjpy","gbpjpy","eurjpy","audusd","usdcad"}
TF="30min"; HOLD=48
FEATS=["hour","dow","long","norm_slope","atr_pct","ret12","rr"]  # numeric

def load(s):
    df=pd.read_parquet(os.path.join(DS,f"{s}_m5_clean.parquet"))
    if not isinstance(df.index,pd.DatetimeIndex):
        tc="time" if "time" in df.columns else df.columns[0]; df=df.set_index(pd.to_datetime(df[tc]))
    return df[["open","high","low","close","volume"]].sort_index()

def trail_gb(H,L,C,fb,end,entry,risk,lng,arm=1.0,trail=0.75,gba=0.6,gbf=0.4):
    sl=entry-risk if lng else entry+risk
    def favR(p): return ((p-entry) if lng else (entry-p))/risk
    armed=False; ts=sl; peak=0.0
    for j in range(fb,end+1):
        if peak>=gba:
            g=entry+peak*(1-gbf)*risk if lng else entry-peak*(1-gbf)*risk; ts=max(ts,g) if lng else min(ts,g)
        adv=L[j] if lng else H[j]
        if (adv<=ts) if lng else (adv>=ts): return favR(ts)
        ext=H[j] if lng else L[j]; f=favR(ext); peak=max(peak,f)
        if f>=arm:
            if not armed: armed=True; ts=entry
            c=(ext-trail*risk) if lng else (ext+trail*risk); ts=max(ts,c) if lng else min(ts,c)
    return favR(C[end])

rows=[]
for fileSym,(lab,spr) in BOOK.items():
    feat=features.build(data.tag_sessions(data.resample(load(fileSym),TF)))
    o=feat["open"].values;H=feat["high"].values;L=feat["low"].values;C=feat["close"].values
    reg=feat["regime"].values;sess=feat["session"].values
    ns=feat["norm_slope"].values if "norm_slope" in feat else np.zeros(len(feat))
    ap=feat["atr_pct"].values if "atr_pct" in feat else np.zeros(len(feat))
    cl=feat["close"].values;n=len(feat);half=spr/2+spr*0.05
    setups=FX if lab in FXSET else INDEX
    for nm in setups:
        if nm not in REG: continue
        for sg in REG[nm]().generate(feat):
            i=sg.i
            if i+1>=n or i<20: continue
            fb=i+1;lng=(sg.direction.value=="LONG");entry=o[fb]+half if lng else o[fb]-half
            risk=(entry-sg.sl) if lng else (sg.sl-entry)
            if risk<=0: continue
            R=trail_gb(H,L,C,fb,min(fb+HOLD,n-1),entry,risk,lng)
            rows.append({"t":feat.index[i],"sym":lab,"setup":nm,"regime":str(reg[i]),"session":str(sess[i]),
                "hour":int(feat.index[i].hour),"dow":int(feat.index[i].dayofweek),"long":int(lng),
                "norm_slope":float(ns[i]),"atr_pct":float(ap[i]),
                "ret12":float(cl[i]/cl[i-12]-1) if i>=12 else 0.0,"rr":float(abs(sg.tp-entry)/risk),
                "R":R,"win":int(R>0)})
df=pd.DataFrame(rows).sort_values("t").reset_index(drop=True)
cat=pd.get_dummies(df[["setup","regime","session","sym"]],prefix=["s","r","ses","sym"])
num=df[FEATS].astype(float)
Xdf=pd.concat([num,cat],axis=1).replace([np.inf,-np.inf],0.0).fillna(0.0)
cols=list(Xdf.columns); X=Xdf.values; y=df["win"].values; Rv=df["R"].values
print(f"{len(df)} trades all-symbols, base exp {Rv.mean():+.4f}R win {y.mean()*100:.1f}%")
# OOS validate (65/35) then refit on ALL for deployment
k=int(len(df)*0.65)
sc=StandardScaler().fit(X[:k])
clf=GradientBoostingClassifier(n_estimators=200,max_depth=3,learning_rate=0.05,subsample=0.8,random_state=1)
clf.fit(sc.transform(X[:k]),y[:k])
p=clf.predict_proba(sc.transform(X[k:]))[:,1]; Rte=Rv[k:]
print(f"OOS baseline exp {Rte.mean():+.4f}R | P>=0.55 keep {(p>=.55).mean()*100:.0f}% exp {Rte[p>=.55].mean():+.4f}R | P>=0.5 keep {(p>=.5).mean()*100:.0f}% exp {Rte[p>=.5].mean():+.4f}R")
# deploy model: refit scaler+clf on FULL data
scF=StandardScaler().fit(X); clfF=GradientBoostingClassifier(n_estimators=200,max_depth=3,learning_rate=0.05,subsample=0.8,random_state=1).fit(scF.transform(X),y)
out=os.path.join(ROOT,"bot","data","meta_model.pkl")
with open(out,"wb") as f:
    pickle.dump({"clf":clfF,"scaler":scF,"columns":cols,"numeric":FEATS,
                 "min_pwin":0.50,"trained":str(pd.Timestamp.utcnow()),"n":len(df)},f)
print("saved ->",out,"|",len(cols),"features")
