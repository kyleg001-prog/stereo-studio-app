using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Windows;

public partial class Studio {
 const string UvUrl="https://files.pythonhosted.org/packages/bf/58/06a44d31faa6c149eb8ff52b5f8788a1a7ab49a99600d648c49c96d0f53d/uv-0.14.0-py3-none-win_amd64.whl";
 const string WheelHash="bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587a934f42ecb3";
 const string UvHash="6f6a56ca3972fb9cee588969bb47ae8578c8a19e484eb3cb6bea3aeaca8f4646";
 bool installing,stopSetup;
 string stopFile;
 WebClient bootstrap;
 static void VerifyDownload(string file,string expected){
    using(var input=File.OpenRead(file))
    using(var sha=SHA256.Create()){
       string hash=BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
       if(hash!=expected)throw new InvalidDataException("Checksum mismatch. Move this file aside and retry.\n"+file);
    }
 }
 static bool CanInstall(string root){
    if(!Directory.Exists(root))return true;
    if(File.Exists(Path.Combine(root,".studio-setup","managed")))return true;
    return !Directory.EnumerateFileSystemEntries(root).Any(p=>Path.GetFileName(p)!="stereo_tools");
 }
 void SetupLine(string line){
    if(String.IsNullOrWhiteSpace(line))return;
    var report=F("Report");
    report.AppendText(line+Environment.NewLine);
    report.ScrollToEnd();
 }
 void StopIfRequested(){
    if(stopSetup)throw new OperationCanceledException();
 }
 async Task PrepareUv(string folder){
    string wheel=Path.Combine(folder,"uv.whl"),exe=Path.Combine(folder,"uv.exe");
    if(!File.Exists(exe)){
       SetupLine("Downloading the private Python installer (uv 0.14.0)...");
       if(!File.Exists(wheel)){
          ServicePointManager.SecurityProtocol|=SecurityProtocolType.Tls12;
          using(bootstrap=new WebClient()){
             await bootstrap.DownloadFileTaskAsync(new Uri(UvUrl),wheel+".partial");
             VerifyDownload(wheel+".partial",WheelHash);
             File.Move(wheel+".partial",wheel);
          }
          bootstrap=null;
       }
       VerifyDownload(wheel,WheelHash);
       using(var stream=File.OpenRead(wheel))
       using(var zip=new ZipArchive(stream,ZipArchiveMode.Read))
       using(var src=zip.GetEntry("uv-0.14.0.data/scripts/uv.exe").Open())
       using(var dst=File.Create(exe+".partial"))src.CopyTo(dst);
       VerifyDownload(exe+".partial",UvHash);
       File.Move(exe+".partial",exe);
    }
    VerifyDownload(exe,UvHash);
 }
 async Task InstallStep(string program,string args){
    StopIfRequested();
    var psi=new ProcessStartInfo(program,args){WorkingDirectory=Runtime,UseShellExecute=false,CreateNoWindow=true,
       RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
    var env=psi.EnvironmentVariables;
    foreach(string key in env.Keys.Cast<string>().Select(k=>k.ToUpperInvariant()).Where(k=>k.StartsWith("UV_")||k.StartsWith("PIP_")||k.StartsWith("PYTHON")||k=="VIRTUAL_ENV").ToArray())env.Remove(key);
    env["UV_PYTHON_INSTALL_DIR"]=Path.Combine(Runtime,"py");
    env["UV_CACHE_DIR"]=Path.Combine(Runtime,"cache");
    env["UV_HTTP_TIMEOUT"]="180";
    env["PYTHONUTF8"]="1";env["PYTHONNOUSERSITE"]="1";
    env["STUDIO_STOP"]=stopFile;
    int code=await Task.Run(()=>{
       using(var p=new Process{StartInfo=psi}){
          DataReceivedEventHandler log=(o,e)=>{
             if(e.Data!=null)w.Dispatcher.Invoke(new Action(()=>SetupLine(e.Data)));
          };
          p.OutputDataReceived+=log;p.ErrorDataReceived+=log;
          p.Start();p.BeginOutputReadLine();p.BeginErrorReadLine();p.WaitForExit();
          return p.ExitCode;
       }
    });
    StopIfRequested();
    if(code!=0)throw new InvalidOperationException("Setup stopped with code "+code+". Review the log above and retry.");
 }
 async void InstallDependencies(){
    if(installing){
       stopSetup=true;B("Install").IsEnabled=false;
       if(bootstrap!=null)bootstrap.CancelAsync();
       try{File.WriteAllText(stopFile,"stop");}catch(Exception ex){SetupLine(ex.Message);}
       SetupLine("Stopping after the current step...");
       return;
    }
    if(checking||running||Busy())return;
    string root=Runtime;
    bool done=false,toolsOnly=ready;
    try{
       bool tools=Q<System.Windows.Controls.CheckBox>("IncludeMultiview").IsChecked==true;
       if(toolsOnly&&!tools){
          Say("Core dependencies are ready. Select Include H.264 MVC and MV-HEVC tools to add missing tools.");
          return;
       }
       if(!toolsOnly&&!CanInstall(root)){
          Say("This folder already contains files. Select an empty folder for a new engine or check an existing working engine to add multiview tools.");
          return;
       }
       if(!Environment.Is64BitOperatingSystem||!Path.IsPathRooted(root)||root.StartsWith(@"\\"))
          throw new InvalidOperationException("Choose a writable local directory on 64-bit Windows.");
       string prompt=toolsOnly?"Add missing multiview tools to this engine?\n\n"+root+
          "\n\nExisting tools, Python packages and models will be kept.":
          "Set up Stereo Studio in this folder?\n\n"+root+
          "\n\nDownloads several GB from PyPI, Astral, PyTorch, GitHub and Hugging Face. Installs private Python 3.11, worker packages, StereoGraft, ProPainter and model files. No system Python or driver changes."+
          "\n\nReview the upstream terms in Installation guide before use. DA3 Large and ProPainter have noncommercial restrictions.";
       if(tools)prompt+="\n\nIncludes x264 MVC and x265 multiview from the app package, plus tsMuxeR and edge264mvc from GitHub (up to 2.4 MB).";
       if(MessageBox.Show(w,prompt,"Auto-install dependencies",MessageBoxButton.YesNo,MessageBoxImage.Information,MessageBoxResult.No)!=MessageBoxResult.Yes)return;
       if(Busy()||running||checking||root!=Runtime||(!toolsOnly&&!CanInstall(root)))return;
       string folder=Path.Combine(root,".studio-setup");
       Directory.CreateDirectory(folder);
       using(var guard=new FileStream(Path.Combine(folder,"install.lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None)){
          string marker=Path.Combine(folder,"managed");
          if(!toolsOnly&&!File.Exists(marker))File.WriteAllText(marker,"Stereo Studio");
          stopFile=Path.Combine(folder,Guid.NewGuid().ToString("N")+".stop");
          stopSetup=false;installing=true;ready=false;checking=true;inspectNo++;debounce.Stop();
          B("Install").Content="Stop setup";T("Readiness").Text="Installing";
          F("Report").Text="Installing into "+root+Environment.NewLine;
          Freeze(true);Update();
          string args="-I -X utf8 -u \""+Path.Combine(home,"renderer","install.py")+"\"";
          if(!toolsOnly){
             await PrepareUv(folder);
             string uv=Path.Combine(folder,"uv.exe");
             SetupLine("Setting up private Python 3.11...");
             await InstallStep(uv,"python install --no-config --no-bin --no-registry --no-progress 3.11.18");
             if(!File.Exists(Python))await InstallStep(uv,"venv --no-config --no-project --managed-python --no-python-downloads --allow-existing --python 3.11.18 venv");
             await InstallStep(Python,args);
          }
          if(tools){
             SetupLine("Checking H.264 MVC and MV-HEVC tools...");
             await InstallStep(Python,args+" --multiview");
          }
          done=true;
       }
    }catch(OperationCanceledException){SetupLine("Stopped. Run Auto-install dependencies again to continue.");}
    catch(Exception ex){
       if(installing)SetupLine(stopSetup?"Setup stopped. Run Auto-install dependencies again to continue.":ex.Message);
       else Say(ex.Message);
    }finally{
       if(installing){
          bootstrap=null;installing=false;checking=false;Freeze(false);
          B("Install").Content="Auto-install dependencies…";
          ready=toolsOnly;
          T("Readiness").Text=ready?"System ready":"Setup required";Update();
          if(done){Remember();Check();Schedule();}
       }
    }
 }
}
