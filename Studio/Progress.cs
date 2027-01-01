using System;
using System.Windows;
using System.Windows.Controls;
using D=System.Collections.Generic.Dictionary<string,object>;

public partial class Studio {
 D currentStats,externalStats;
 bool monitoring,resumable;
 int monitoredPid;
 DateTime nextMonitor,statsReceived;
 string resumeKey="";

 static string Eta(double seconds,double age=0){
    if(seconds<0)return "Estimating…";
    seconds=Math.Max(1,seconds-age);
    int whole=(int)Math.Ceiling(seconds);
    int minutes=(int)Math.Round(seconds/60);
    string span=whole<60?whole+" sec":whole<600?(whole/60)+" min "+(whole%60)+" sec":
       minutes>=60?(minutes/60)+" hr "+(minutes%60)+" min":minutes+" min";
    DateTime end=DateTime.Now.AddSeconds(seconds);
    string clock=whole<600?"h:mm:ss tt":"h:mm tt";
    return "~"+span+" left   ·   ETA "+end.ToString(end.Date==DateTime.Today?clock:"ddd "+clock);
 }
 void ShowProgress(D data){
    double part=Convert.ToDouble(data["batchPercent"]),total=Convert.ToDouble(data["progress"]);
    T("Detail").Visibility=Visibility.Collapsed;
    Q<StackPanel>("BatchMeter").Visibility=Q<DockPanel>("TotalMeter").Visibility=Visibility.Visible;
    T("BatchLabel").Text="Batch "+Get(data,"batch")+"   ·   "+part.ToString("0.0")+"%";
    T("TotalLabel").Text="Overall   ·   "+total.ToString("0.0")+"%";
    double age=data==currentStats?Math.Max(0,(DateTime.UtcNow-statsReceived).TotalSeconds):0;
    T("BatchETA").Text=part>=100?"Batch encoded":Eta(Convert.ToDouble(data["batchSeconds"]),age);
    T("TotalETA").Text=total>=100?"Complete":Eta(Convert.ToDouble(data["totalSeconds"]),age);
    Q<Border>("BatchFill").Width=Q<Grid>("BatchBar").ActualWidth*part/100;
    Q<Border>("Fill").Width=Q<Grid>("Bar").ActualWidth*total/100;
 }
 async void MonitorJob(int pid){
    if(monitoredPid!=pid){externalStats=null;monitoredPid=pid;nextMonitor=DateTime.MinValue;}
    if(monitoring||DateTime.UtcNow<nextMonitor||!System.IO.File.Exists(Python))return;
    string engine=Runtime;
    monitoring=true;
    try{
       await Invoke(Request("monitor"),data=>{
         if(!running&&monitoredPid==pid&&engine==Runtime&&data.ContainsKey("batchPercent"))externalStats=data;
       });
    }catch{externalStats=null;} // Original status text stays visible if the log is unavailable.
    finally{monitoring=false;nextMonitor=DateTime.UtcNow.AddSeconds(5);}
 }
 async void CheckResume(){
    try{
       var req=Request("checkpoint");
       string key=Json().Serialize(req);
       if(key!=resumeKey){
          resumeKey=key;resumable=false;
          await System.Threading.Tasks.Task.Delay(400);
          if(running||key!=resumeKey||otherBusy||!validVideo)return;
          await Invoke(req,d=>{if(!running&&key==resumeKey)resumable=(bool)d["resumable"];});
          if(running||key!=resumeKey||otherBusy)return;
       }
       if(resumable)B("Run").Content="Resume";
    }catch{resumable=false;resumeKey="";}
 }
}
