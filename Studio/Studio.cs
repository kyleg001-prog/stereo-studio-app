using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Markup;
using System.Windows.Interop;
using System.Runtime.InteropServices;
using System.Windows.Threading;
using System.IO;
using System.Linq;
using System.Text;
using System.Diagnostics;
using System.Reflection;
using System.Globalization;
using System.Web.Script.Serialization;
using System.Collections.Generic;
using System.Threading.Tasks;
using System.Text.RegularExpressions;
using D=System.Collections.Generic.Dictionary<string,object>;
using Forms=System.Windows.Forms;

[assembly: AssemblyTitle("Stereo Studio")]
[assembly: AssemblyProduct("Stereo Studio")]
[assembly: AssemblyVersion("0.9.14.0")]

public class Setting {
 public string key,tip;
 public double value,minimum,maximum,step;
 public bool integer;
}
public class Stage { public string name,step; public Setting[] settings; }
public partial class Studio {
 [DllImport("dwmapi.dll")]
 static extern int DwmSetWindowAttribute(IntPtr hwnd,int attribute,ref int value,int size);
 static void DarkCaption(Window window){
    window.SourceInitialized+=(o,e)=>{
       if(SystemParameters.HighContrast)return;
       IntPtr hwnd=new WindowInteropHelper(window).Handle;
       // DWM immersive dark mode, plus explicit COLORREF values on Windows 11.
       int dark=1,caption=0x271C15,text=0xF9F2ED;
       if(DwmSetWindowAttribute(hwnd,20,ref dark,4)!=0)DwmSetWindowAttribute(hwnd,19,ref dark,4);
       DwmSetWindowAttribute(hwnd,35,ref caption,4);
       DwmSetWindowAttribute(hwnd,36,ref text,4);
    };
 }
 static string home=AppDomain.CurrentDomain.BaseDirectory;
 static string ProfileDirectory(string directory){
    // Keep preferences outside the installation. Never read another copy's
    // source, output, batch images or engine path from the old shared file.
    var path=Path.GetFullPath(directory).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar).ToUpperInvariant();
    using(var hash=System.Security.Cryptography.SHA256.Create()){
       var id=BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(path)),0,16).Replace("-","");
       return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"StereoStudioV9","profiles",id);
    }
 }
 static readonly string local=ProfileDirectory(home);
 static readonly string prefs=Path.Combine(local,"last.json");
 static string bridge=Path.Combine(home,"Studio","bridge.py");
 static string Resource(string s) { using(var f=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream(s)))return f.ReadToEnd(); }
 static JavaScriptSerializer Json(){return new JavaScriptSerializer(){MaxJsonLength=10000000};}
 static string Get(D d,string k){return d.ContainsKey(k)?Convert.ToString(d[k],CultureInfo.InvariantCulture):"";}
 Window w;
 Stage[] stages;
 Dictionary<string,double> vals=new Dictionary<string,double>();
 string pause, logfile="",sheet="",error="",message="",lastSource="",lastOutput="";
 bool running,ready,checking,validVideo,stopping,initial=true,otherBusy;
 int stageIndex=0,inspectNo;
 int audioIndex=0,subIndex=-1;
 string subtitleFile="";
 static readonly string[] encoderKeys={"nvenc","x264","x265"};
 string EncoderKey {get{return encoderKeys[Math.Max(0,Menu("Encoder").SelectedIndex)];}}
 string sourceTransfer="";
 bool sourceHdr10;
 bool HdrLayout {get{return SelectedFormat.Packed&&!SelectedFormat.Anaglyph&&!SelectedFormat.VR360;}}
 string HdrSetting {get{return SelectedFormat.VR180?"vr_hdr_to_sdr":"hdr_to_sdr";}}
 bool PreserveHdr {get{return sourceHdr10&&HdrLayout&&vals[HdrSetting]==0;}}
 bool CpuEncoder {get{return SelectedFormat.Packed&&(PreserveHdr||EncoderKey!="nvenc");}}
 ComboBoxItem ExternalItem(){
    return new ComboBoxItem{Content="File  ·  "+Path.GetFileName(subtitleFile),Tag=-2,ToolTip=subtitleFile};
 }
 void ChooseSubtitle(){
    var dlg=new Microsoft.Win32.OpenFileDialog{Title="Choose subtitles to burn in",Filter="Subtitle files|*.srt;*.ass;*.ssa;*.vtt"};
    if(dlg.ShowDialog(w)!=true)return;
    SetSubtitle(dlg.FileName);
 }
 void SetSubtitle(string file){
    if(SelectedFormat.VR360){Say("SBS 360 does not support subtitle burn-in.");return;}
    subtitleFile=file;
    var box=Menu("SubTrack");
    var old=box.Items.Cast<ComboBoxItem>().FirstOrDefault(i=>(int)i.Tag==-2);
    if(old!=null)box.Items.Remove(old);
    var item=ExternalItem();box.Items.Insert(1,item);box.SelectedItem=item;
 }
 bool fillingTracks;
 ComboBox Menu(string key){return Q<ComboBox>(key);}
 void FillTracks(D d){
    fillingTracks=true;
    try{
       foreach(bool sub in new[]{false,true}){
          var box=Menu(sub?"SubTrack":"AudioTrack");
          box.Items.Clear();
          if(sub)box.Items.Add(new ComboBoxItem{Content="Off",Tag=-1});
          string key=sub?"subtitleTracks":"audioTracks";
          if(sub&&subtitleFile!="")box.Items.Add(ExternalItem());
          if(d!=null)foreach(var track in Json().Deserialize<D[]>(Json().Serialize(d[key]))){
             int index=Convert.ToInt32(track["index"]);
             string label=Get(track,"label");
             bool allowed=!sub||(bool)track["supported"];
             box.Items.Add(new ComboBoxItem{Content=label+(allowed?"":" (unsupported)"),Tag=index,IsEnabled=allowed,ToolTip=label,DataContext=sub?null:track});
          }
          if(box.Items.Count==0)box.Items.Add(new ComboBoxItem{Content=d==null?"Choose a source":"No audio",Tag=0});
          box.SelectedItem=box.Items.Cast<ComboBoxItem>().FirstOrDefault(i=>i.IsEnabled&&(int)i.Tag==(sub?subIndex:audioIndex))??box.Items[0];
          if(sub)subIndex=(int)((ComboBoxItem)box.SelectedItem).Tag;
          else audioIndex=(int)((ComboBoxItem)box.SelectedItem).Tag;
          box.ToolTip=((ComboBoxItem)box.SelectedItem).ToolTip??((ComboBoxItem)box.SelectedItem).Content;
       }
    }finally{fillingTracks=false;}
    TrackState();
 }
 void TrackState(){
    if(fillingTracks)return;
    var a=Menu("AudioTrack");var b=Menu("SubTrack");
    if(a.SelectedItem!=null){audioIndex=(int)((ComboBoxItem)a.SelectedItem).Tag;a.ToolTip=((ComboBoxItem)a.SelectedItem).Content;}
    if(b.SelectedItem!=null){subIndex=(int)((ComboBoxItem)b.SelectedItem).Tag;b.ToolTip=((ComboBoxItem)b.SelectedItem).Content;}
    string mode=Menu("AudioMode").SelectedItem as string;
    bool all=mode=="Copy all tracks";
    a.IsEnabled=mode!="Mute"&&!all&&a.Items.Count>1;
    a.Visibility=all?Visibility.Collapsed:Visibility.Visible;
    var summary=T("AllAudio");
    summary.Visibility=all?Visibility.Visible:Visibility.Collapsed;
    summary.Text=a.Items.Count>1?"All "+a.Items.Count+" tracks  ·  Original audio":Convert.ToString(a.ToolTip);
    summary.ToolTip=String.Join("\n",a.Items.Cast<ComboBoxItem>().Select(i=>Convert.ToString(i.Content)));
    b.IsEnabled=b.Items.Count>1;
    if(subIndex==-2)b.ToolTip=subtitleFile;
    Menu("SubDepth").IsEnabled=subIndex!=-1;
    if(!initial){message="";Summary();Update();}
 }
 const string VrDolby="Dolby Digital 5.1";
 static readonly string[] audioModes={"Auto","Copy selected","Copy all tracks","AAC stereo","Mute"};
 bool vrMenus;
 string normalEncoder="nvenc",normalAudio="Auto",vrEncoder="nvenc",vrAudio=VrDolby;
 void SaveOutputMenus(){
    string audio=(string)Menu("AudioMode").SelectedItem;
    if(vrMenus){vrEncoder=EncoderKey;vrAudio=audio;}
    else{normalEncoder=EncoderKey;normalAudio=audio;}
 }
 void LoadOutputMenus(bool vr){
    vrMenus=vr;
    var audio=Menu("AudioMode");
    audio.ItemsSource=vr?new[]{VrDolby}.Concat(audioModes).ToArray():audioModes;
    string choice=vr?vrAudio:normalAudio;
    audio.SelectedItem=audio.Items.Contains(choice)?choice:audio.Items[0];
    Menu("Encoder").SelectedIndex=Math.Max(0,Array.IndexOf(encoderKeys,vr?vrEncoder:normalEncoder));
 }
 void SetupTracks(){
    B("SubBrowse").Click+=(o,e)=>ChooseSubtitle();
    Menu("Encoder").ItemsSource=new[]{"NVENC · H.264","x264 · H.264","x265 · HEVC"};
    Menu("Encoder").SelectedIndex=0;
    Menu("Encoder").SelectionChanged+=(o,e)=>{
       message="";Summary();if(stages[stageIndex].step=="encode")StageView(stageIndex);Update();
    };
    Menu("AudioMode").ItemsSource=audioModes;
    Menu("AudioMode").SelectedIndex=0;
    var depth=Menu("SubDepth");
    for(int i=-12;i<=12;i++)depth.Items.Add(i==0?"Screen  ·  0":i<0?"Behind  "+i+" px":"Closer  +"+i+" px");
    depth.SelectedIndex=12;
    FillTracks(null);
    foreach(var name in new[]{"AudioMode","AudioTrack","SubTrack"})Menu(name).SelectionChanged+=(o,e)=>TrackState();
 }
 double percent=0;
 DispatcherTimer refresh=new DispatcherTimer(),debounce=new DispatcherTimer();
 T Q<T>(string n) where T:class {return (T)w.FindName(n);}
 TextBlock T(string name){return Q<TextBlock>(name);}
 TextBox F(string n){return Q<TextBox>(n);}
 Button B(string n){return Q<Button>(n);}
 RadioButton R(string n){return Q<RadioButton>(n);}
 static SolidColorBrush Brush(string s){return (SolidColorBrush)new BrushConverter().ConvertFromString(s);}
 static string S(double v){return v.ToString("0.###",CultureInfo.InvariantCulture);}
 // Use the same limits and displayed units as the slider, including scaled bitrates.
 class NumberField : TextBox {
    readonly Slider slider;
    readonly double step;
    readonly TextBlock help;
    readonly string normalHelp;
    readonly Brush normalColor;
    readonly Action<double> apply;
    public NumberField(Slider control,string label,TextBlock hint,double increment,Action<double> setValue){
       slider=control;step=increment;help=hint;normalHelp=hint.Text;normalColor=hint.Foreground;apply=setValue;
       Width=78;Padding=new Thickness(7,3,7,3);Margin=new Thickness(10,0,0,0);
       Foreground=Brush("#66EBCC");FontWeight=FontWeights.SemiBold;FontSize=15;
       TextAlignment=TextAlignment.Right;VerticalAlignment=VerticalAlignment.Center;
       System.Windows.Automation.AutomationProperties.SetName(this,label+" value");
       System.Windows.Automation.AutomationProperties.SetName(slider,label);
       ToolTipService.SetInitialShowDelay(this,250);
       PreviewMouseLeftButtonDown+=(o,e)=>{if(!IsKeyboardFocusWithin){e.Handled=true;Focus();}};
       GotKeyboardFocus+=(o,e)=>SelectAll();
       LostKeyboardFocus+=(o,e)=>Finish(false);
       PreviewKeyDown+=(o,e)=>{if(EditKey(e.Key))e.Handled=true;};
       slider.ValueChanged+=(o,e)=>RefreshValue();
       RefreshValue();
    }
    string Limits {get{return "Enter "+S(slider.Minimum)+" to "+S(slider.Maximum)+" in steps of "+S(step)+".";}}
    public bool EditKey(Key key){
       if(key!=Key.Enter&&key!=Key.Escape)return false;
       if(key==Key.Escape)RefreshValue();
       else if(!Finish(true))return true;
       slider.Focus();
       return true;
    }
    public void RefreshValue(){
       Text=S(slider.Value);ToolTip=Limits+" Enter applies the value. Esc cancels.";
       help.Text=normalHelp;help.Foreground=normalColor;
    }
    public bool Finish(bool showError){
       double n;
       if(double.TryParse(Text.Trim().Replace(',','.'),NumberStyles.AllowLeadingSign|NumberStyles.AllowDecimalPoint,
               CultureInfo.InvariantCulture,out n)&&n>=slider.Minimum&&n<=slider.Maximum){
          double ticks=(n-slider.Minimum)/step;
          if(Math.Abs(ticks-Math.Round(ticks))<.000001){
             double v=Math.Round(slider.Minimum+Math.Round(ticks)*step,4);
             if(Math.Abs(v-slider.Value)>.000001)apply(v);
             RefreshValue();return true;
          }
       }
       if(showError){
          help.Text=Limits+" Press Esc to cancel.";help.Foreground=Brush("#FFB69B");SelectAll();
       }else RefreshValue();
       return false;
    }
 }
 NumberField NumberEditor(Slider slider,string label,TextBlock help,double step,Action<double> apply){
    return new NumberField(slider,label,help,step,apply){Style=(Style)w.FindResource(typeof(TextBox))};
 }
 void Say(string s){MessageBox.Show(w,s,"Stereo Studio",MessageBoxButton.OK,MessageBoxImage.Information);}
 void Go(int p){for(int i=0;i<5;i++)Q<FrameworkElement>("Page"+i).Visibility=i==p?Visibility.Visible:Visibility.Collapsed;R("Nav"+p).IsChecked=true;}
 void Set(string title,string detail,double value) {
    Q<StackPanel>("BatchMeter").Visibility=Q<DockPanel>("TotalMeter").Visibility=Visibility.Collapsed;
    T("Detail").Visibility=Visibility.Visible;
    T("Status").Text=title;T("Detail").Text=detail;T("Detail").ToolTip=detail;
    Q<Border>("Fill").Width=Math.Max(0,Math.Min(1,value/100))*Q<Grid>("Bar").ActualWidth;
 }
 string Runtime {get{return F("Runtime").Text;}}
 string Python {get{return Path.Combine(Runtime,"venv","Scripts","python.exe");}}
 static string Label(string name){
    if(name=="vr_fov")return "Horizontal field of view (°)";
    if(name=="exposure_ev")return "Exposure (EV)";
    if(name=="bt_saturation")return "BT.2390 saturation";
    if(name=="bt_target")return "SDR target peak (nits)";
    if(name=="bt_input_ev")return "HDR exposure before mapping (EV)";
    if(name=="rh_saturation")return "Reinhard saturation";
    string[] keys={"near_px","far_px","face_px","ransac_px","quality","target_mbps","raft_iterations","search_frames","features","face_interval","min_depth_gap"};
    string[] labels={"Foreground separation (px)","Background separation (px)","Subject target (px)","Alignment tolerance (px)","NVENC quality (CQ)","Target bitrate (Mbps)","RAFT iterations","Search radius (frames)","Tracking points","Detection interval (frames)","Minimum depth gap"};
    int i=Array.IndexOf(keys,name);return i>=0?labels[i]:Char.ToUpper(name[0])+name.Substring(1).Replace('_',' ');
 }
 class Profile {
    public readonly string key,type,title;
    public readonly int width,height,scale;
    public Profile(string id,string family,string label,int w,int h,int factor){
       key=id;type=family;title=label;width=w;height=h;scale=factor;
    }
    public string Extension {get{return Packed&&!VR?".mkv":type=="H.264 MVC"?".m2ts":".mp4";}}
    public string FileTag {get{
       if(type=="Top and Bottom")return "TAB";
       if(type=="H.264 MVC")return "MVC";
       return type.Replace("Anaglyph ","").Replace("/","-");
    }}
    public bool Anaglyph {get{return type.StartsWith("Anaglyph");}}
    public bool VR180 {get{return type=="SBS 180";}}
    public bool VR360 {get{return type=="SBS 360";}}
    public bool VR {get{return VR180||VR360;}}
    public bool Packed {get{return type=="SBS"||type=="Top and Bottom"||Anaglyph||VR;}}
    public bool Stacked {get{return type=="Top and Bottom";}}
    public bool UHD {get{return !VR360&&key.StartsWith("4K");}}
    public bool Experimental {get{return type=="SVAF 2ES"||type=="MV-HEVC";}}
    public string MenuTitle {get{return Experimental?type+"  ·  Experimental":type;}}
    public string Geometry {get{
       if(Anaglyph)return width+" × "+height+"   ·   Single color-filtered frame";
       if(!Packed)return (width/2)+" × "+height+" per eye   ·   Two views";
       return width+" × "+height+" packed   ·   "+(Stacked?width:width/2)+" × "+(Stacked?height/2:height)+" per eye";
    }}
    public override string ToString(){return title;}
 }
 static readonly Profile[] formats={
    new Profile("1080p","SBS","1080p Half",1920,1080,1),
    new Profile("1080p-full","SBS","1080p Full",3840,1080,2),
    new Profile("4K","SBS","4K Half",3840,2160,2),
    new Profile("4K-vr180","SBS 180","4K · 1920/eye",3840,1920,2),
    new Profile("HD-vr180","SBS 180","HD · 960/eye",1920,960,1),
    new Profile("4K-vr360","SBS 360","4K · 1920/eye",3840,1920,1),
    new Profile("1080p-tab","Top and Bottom","1080p Half",1920,1080,1),
    new Profile("1080p-full-tab","Top and Bottom","1080p Full",1920,2160,2),
    new Profile("4K-tab","Top and Bottom","4K Half",3840,2160,2),
    new Profile("1080p-rb","Anaglyph Red/Blue","1080p",1920,1080,1),
    new Profile("4K-rb","Anaglyph Red/Blue","4K",3840,2160,2),
    new Profile("1080p-rc","Anaglyph Red/Cyan","1080p",1920,1080,1),
    new Profile("4K-rc","Anaglyph Red/Cyan","4K",3840,2160,2),
    new Profile("1080p-svaf","SVAF 2ES","1080p",3840,1080,2),
    new Profile("720p-svaf","SVAF 2ES","720p",2560,720,1),
    new Profile("1080p-mvc","H.264 MVC","1080p",3840,1080,2),
    new Profile("1080p-mvhevc","MV-HEVC","1080p",3840,1080,2),
    new Profile("4K-mvhevc","MV-HEVC","4K",7680,2160,2)
 };
 ComboBox Types {get{return Q<ComboBox>("OutputType");}}
 ComboBox Sizes {get{return Q<ComboBox>("Resolution");}}
 Profile SelectedFormat {get{return Sizes.SelectedItem as Profile??formats[0];}}
 double RateScale {get{return SelectedFormat.scale;}}
 double sourceFPS,sourceSeconds;
 int sourceWidth,sourceHeight;
 bool HdSource {get{return sourceWidth<=1920&&sourceHeight<=1080;}}
 string CanvasMode {get{return R("NativeFast").IsChecked==true?"NativeFast":R("Upscale").IsChecked==true?"Upscale":"Native";}}
 bool UseNative {get{return SelectedFormat.UHD&&CanvasMode!="Upscale";}}
 void RestoreCanvas(string mode){R(mode=="Upscale"||mode=="NativeFast"?mode:"Native").IsChecked=true;}
 void SelectProfile(string id){
    var profile=formats.FirstOrDefault(x=>x.key==id)??formats[0];
    Types.SelectedItem=profile.MenuTitle;
    Sizes.SelectedItem=profile;
 }
 bool autoName=true,writingName;
 static string DefaultName(string source,Profile format,bool preview,string start,string length){
    if(String.IsNullOrWhiteSpace(source))return "";
    string stem=Path.GetFileNameWithoutExtension(source.Trim().Trim('"'));
    string tag="["+format.FileTag+" 3D]";
    if(preview)tag+=" - Preview "+start.Replace(':','-')+" + "+length+"s";
    if(format.VR180)tag+="_SBS_180";
    if(format.VR360)tag+="_SBS_360";
    return stem+tag+format.Extension;
 }
 string OutputName(){
    string name=F("Label").Text.Trim();
    if(name=="")return "";
    return Regex.Replace(name,@"\.(mkv|m2ts|mp4)$","",RegexOptions.IgnoreCase)+SelectedFormat.Extension;
 }
 void RefreshName(){
    if(writingName)return;
    writingName=true;
    try{
       string name=autoName?DefaultName(F("Source").Text,SelectedFormat,R("Preview").IsChecked==true,F("Start").Text.Trim(),F("Length").Text.Trim()):OutputName();
       if(F("Label").Text!=name)F("Label").Text=name;
       F("Label").ToolTip=name==""?"Choose a video to generate a filename.":name;
       B("AutoName").IsEnabled=!autoName;
    }catch(ArgumentException){F("Label").Text="";}
    finally{writingName=false;}
 }
 void UseAutoName(){autoName=true;RefreshName();}
 void BindProfiles(){
    foreach(var mode in new[]{"Native","NativeFast","Upscale"})
       R(mode).Checked+=(o,e)=>{message="";Summary();Update();};
    Types.ItemsSource=formats.Select(p=>p.MenuTitle).Distinct().ToArray();
    Types.SelectionChanged+=(o,e)=>{
       var old=SelectedFormat;
       var list=formats.Where(x=>x.MenuTitle==(string)Types.SelectedItem).ToArray();
       Sizes.ItemsSource=list;
       Sizes.SelectedItem=list.FirstOrDefault(x=>x.title==old.title)??list[0];
    };
    Sizes.SelectionChanged+=(o,e)=>{
       if(Sizes.SelectedItem==null)return;
       if(vrMenus!=SelectedFormat.VR){SaveOutputMenus();LoadOutputMenus(SelectedFormat.VR);}
       RefreshName();
       LayoutStages();
       if(!initial&&sourceTransfer!=""&&sourceTransfer!="SDR"){
          Schedule();
       }
       message="";Summary();if(stages[stageIndex].step=="encode")StageView(stageIndex);Update();
    };
 }
 string ProfileError(){
    var p=SelectedFormat;
    if(p.VR360&&validVideo&&(Math.Abs(sourceAspect-2)>.02||projection=="other"))return "Choose a 2:1 monoscopic 360° panorama. Use SBS 180 for flat video.";
    if(!p.VR360&&subIndex==-2&&!File.Exists(subtitleFile))return "Subtitle file unavailable. Choose another file or turn subtitles off.";
    if(p.type=="H.264 MVC"&&sourceFPS>0&&sourceFPS!=24&&sourceFPS!=23.976)return "MVC requires 23.976 or 24 fps. Choose another output type.";
    string[] files=p.type=="H.264 MVC"?new[]{"x264-mvc.exe","tsMuxeR.exe","edge264mvc.2.dll"}:
                   p.type=="MV-HEVC"?new[]{"x265-mv.exe"}:new string[0];
    foreach(string file in files)if(!File.Exists(Path.Combine(Runtime,"stereo_tools",file)))return "Missing "+file+". See System for setup.";
    return "";
 }
 void Summary(){
    var p=SelectedFormat;
    var selectedAudio=Menu("AudioTrack").SelectedItem as ComboBoxItem;
    var track=selectedAudio==null?null:selectedAudio.DataContext as D;
    string mode=(string)Menu("AudioMode").SelectedItem;
    string audioPlan=track==null?"":Get(track,mode==VrDolby?"vrDolby":"vrAuto");
    T("AudioPlan").Text=p.VR&&(mode=="Auto"||mode==VrDolby)&&!String.IsNullOrEmpty(audioPlan)
        ? "   ·   "+audioPlan : "";
    Q<StackPanel>("RenderMode").Visibility=p.UHD?Visibility.Visible:Visibility.Collapsed;
    T("PackedSize").Text=p.Geometry;
    T("PackedSize").ToolTip=UseNative&&validVideo&&HdSource?"HD source limits detail. Upscale HD will be faster.":null;
    string cq=S(vals["quality"]);
    double mbps=vals["target_mbps"]*RateScale;
    foreach(var name in new[]{"CaptionOptions","CaptionPlane"})
       Q<StackPanel>(name).Visibility=p.VR360?Visibility.Collapsed:Visibility.Visible;
    Q<StackPanel>("EncoderGroup").Visibility=p.Packed&&!p.VR360?Visibility.Visible:Visibility.Collapsed;
    Menu("Encoder").Visibility=PreserveHdr?Visibility.Collapsed:Visibility.Visible;
    T("HdrEncoder").Visibility=PreserveHdr?Visibility.Visible:Visibility.Collapsed;
    string container=p.Extension.Substring(1).ToUpperInvariant();
    T("Quality").Text=p.VR360?"H.264 NVENC  ·  SDR  ·  CQ 16  ·  24 Mbps  ·  MP4":PreserveHdr?"HDR10  ·  HEVC Main 10  ·  CRF "+cq+"  ·  "+S(mbps+(p.scale==1?1:4))+" Mbps max  ·  "+container:
       CpuEncoder?(EncoderKey=="x265"?"HEVC x265":"H.264 x264")+"    ·    CRF "+cq+"    ·    "+S(mbps+(p.scale==1?1:4))+" Mbps max    ·    "+container:
       p.Packed?"H.264 NVENC    ·    CQ "+cq+"    ·    "+S(mbps)+" Mbps   ·   "+container:
       (p.type=="MV-HEVC"?"x265   ·   CPU   ·   CRF "+cq+"   ·   MP4":
       "x264   ·   CPU   ·   CRF "+cq+"   ·   "+S(Math.Min(20,(mbps+(p.scale==1?1:4))/2))+" Mbps max/eye   ·   "+(p.type=="H.264 MVC"?"M2TS":"MP4"));
    string note=ProfileError();
    if(p.Anaglyph)note="Red lens on the left, "+(p.type.EndsWith("Blue")?"blue":"cyan")+" on the right. Leave TV 3D mode off.";
    if(p.VR360&&note=="")note=projection=="360"?"360° SBS  ·  Left eye first  ·  Six overlapping views":"Use a 2:1 monoscopic equirectangular panorama. Play as 360° SBS.";
    else if(p.VR180&&note=="")note=S(vals["vr_fov"])+"° view  ·  "+edgeNames[(int)vals["vr_edge"]]+"  ·  Play as 180° SBS";
    else if(p.Experimental)note="Experimental  ·  "+(note!=""?note:
        "Try a preview on a compatible player.");
    else if(note=="")note=p.type=="H.264 MVC"?"Blu-ray 3D timing requires 23.976 or 24 fps.":
       p.key=="1080p-full-tab"||p.key=="1080p-full"?"Check this frame shape on your display first.":"";
    T("FormatNote").Text=note;T("FormatNote").Visibility=note==""?Visibility.Collapsed:Visibility.Visible;
    FitPreview(w.ActualHeight>0?w.ActualHeight:w.Height);
 }
 void Defaults(){foreach(var a in stages)foreach(var v in a.settings)vals[v.key]=v.value;SelectProfile("1080p");vrEncoder="nvenc";vrAudio=VrDolby;R("Native").IsChecked=true;Summary();Update();}
 string peakInfo="Choose an HDR source to see detected peaks.";
 TextBlock peakText;
 void SelectTone(int method){
    vals["tone_method"]=method;
    StageView(0);Schedule();
 }
 static readonly string[] edgeNames={"Natural fade","Blurred extension","AI extension"};
 static readonly string[] edgeHelp={
    "Fade the original picture to black just inside its edges. Fastest option, with no added scenery.",
    "Stretch and soften the outer colors into a narrow border, then fade to black. No extra AI pass.",
    "ProPainter adds scenery at the edges. Motion alignment and adaptive blending reduce shimmer and reset at scene cuts. Adds render time."
 };
 void ChoiceRow(StackPanel panel,Setting s,string label,string[] names){
    var menu=new ComboBox{ItemsSource=names,SelectedIndex=(int)vals[s.key],MinWidth=254,ToolTip=s.tip};
    var hint=s.key=="vr_edge"?new TextBlock{Text=edgeHelp[menu.SelectedIndex],Foreground=Brush("#AFBFD3"),TextWrapping=TextWrapping.Wrap,FontSize=13,Margin=new Thickness(0,0,0,15)}:null;
    System.Windows.Automation.AutomationProperties.SetName(menu,label);
    menu.SelectionChanged+=(o,e)=>{
       if(menu.SelectedIndex<0)return;
       if(s.key=="tone_method"){SelectTone(menu.SelectedIndex);return;}
       vals[s.key]=menu.SelectedIndex;
       if(hint!=null){hint.Text=edgeHelp[menu.SelectedIndex];Summary();Update();return;}
       if(s.key==HdrSetting){StageView(0);Summary();}
       Schedule();
    };
    var row=new DockPanel{Margin=new Thickness(0,0,0,9)};
    DockPanel.SetDock(menu,Dock.Right);row.Children.Add(menu);
    row.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center,FontWeight=FontWeights.SemiBold,FontSize=15});
    panel.Children.Add(row);
    if(hint!=null)panel.Children.Add(hint);
 }
 void LayoutStages(){
    var items=Q<StackPanel>("StageList").Children;
    int shown=0;
    for(int i=0;i<items.Count;i++){
       var button=(RadioButton)items[i];
       string step=stages[i].step;
       bool active=!SelectedFormat.VR360||step=="scan"||step=="depth"||step=="encode";
       button.Visibility=active?Visibility.Visible:Visibility.Collapsed;
       if(active)button.Content=(++shown).ToString("00")+"     "+StageTitle(stages[i]);
    }
    if(items[stageIndex].Visibility==Visibility.Collapsed)((RadioButton)items[0]).IsChecked=true;
    else StageView(stageIndex);
 }
 string StageTitle(Stage stage){
    if(SelectedFormat.VR360){
       if(stage.step=="depth")return "Spherical depth";
       if(stage.step=="encode")return "SBS 360 encoding";
    }
    return stage.name;
 }
 void StageView(int index){
    if(stageIndex!=index)Q<ScrollViewer>("StageScroll").ScrollToTop();
    stageIndex=index;
    Q<StackPanel>("GradeSample").Visibility=index==0&&Q<Image>("GradeImage").Source!=null?Visibility.Visible:Visibility.Collapsed;
    StackPanel panel=Q<StackPanel>("SettingsPanel");panel.Children.Clear();
    Stage a=stages[index]; panel.Children.Add(new TextBlock{Text=StageTitle(a),Style=(Style)w.FindResource("h")});
    if(SelectedFormat.VR360&&a.step!="scan"){
       bool depth=a.step=="depth";
       Section(panel,depth?"Six overlapping views":"4K SDR  ·  Left eye first",depth?"Depth Anything 3":"H.264 NVENC  ·  MP4");
       string note=depth?"Depth is estimated in six directions and blended across the panorama. Eye separation varies with distance up to 1.35° and decreases near the poles. The two sides join behind you.":
           "The 3840 × 1920 frame holds two 1920 × 1920 views. Play it as 360° equirectangular with Left | Right selected. Each eye expands to a full panorama.";
       panel.Children.Add(new TextBlock{Text=note,TextWrapping=TextWrapping.Wrap,Foreground=Brush("#C4D3E5"),LineHeight=23});
       if(!depth)Section(panel,"CQ 16  ·  24 Mbps target","35 Mbps maximum  ·  Source frame rate");
       return;
    }
    bool fallback=sourceTransfer!=""&&sourceTransfer!="SDR"&&(!sourceHdr10||!HdrLayout);
    bool showMapping=SelectedFormat.VR360||vals[HdrSetting]!=0||fallback;
    foreach(var s in a.settings.OrderBy(v=>v.key=="cut_sensitivity"?3:v.key==HdrSetting?1:
       (v.key=="tone_method"||v.key.StartsWith("rh_")||v.key.StartsWith("bt_"))?2:0)){
      if(s.key=="vr_edge"){
         if(!SelectedFormat.VR180)continue;
         Section(panel,"SBS 180 projection","180° equirectangular  ·  Left eye first");
         ChoiceRow(panel,s,"Edge treatment",edgeNames);
         continue;
      }
      if(s.key=="vr_fov"&&!SelectedFormat.VR180)continue;
      if(s.key=="v10_depth"||s.key=="hair_assist"){
         var switchKey=s.key;
         panel.Children.Add(new Border{Height=1,Background=Brush("#354559"),Margin=new Thickness(0,2,0,13)});
         var toggle=new CheckBox{Content=switchKey=="hair_assist"?"Background-assisted hair mask":"Depth refinement",IsChecked=vals[s.key]!=0,
            Foreground=Brush("#72E7D2"),VerticalContentAlignment=VerticalAlignment.Center,
            FontWeight=FontWeights.SemiBold,FontSize=17,ToolTip=s.tip};
         toggle.Checked+=(o,e)=>{vals[switchKey]=1;};
         toggle.Unchecked+=(o,e)=>{vals[switchKey]=0;};
         panel.Children.Add(toggle);
         panel.Children.Add(new TextBlock{Text=s.tip,Foreground=Brush("#AFBFD3"),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(19,5,0,8)});
         continue;
      }
      if(s.key=="hdr_to_sdr"||s.key=="vr_hdr_to_sdr"){
         if(s.key!=HdrSetting)continue;
         if(SelectedFormat.VR360){Section(panel,"HDR to SDR tone mapping","SBS 360  ·  Only applies to HDR videos");continue;}
         Section(panel,SelectedFormat.VR180?"SBS 180 HDR output":"HDR output","Only applies to HDR videos");
         ChoiceRow(panel,s,"Color output",new[]{"Preserve source HDR","Convert to SDR"});
         string hint=fallback?"This source or format requires SDR. The mapping method below will be used.":
            showMapping?"Convert HDR to BT.709 SDR using the mapping method below.":
            "Preserving HDR10 requires HEVC Main 10 playback. The on-screen preview is SDR.";
         panel.Children.Add(new TextBlock{Text=hint,Foreground=Brush("#B6C6D9"),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,1,0,15)});
         continue;
      }
      if(!showMapping&&(s.key=="tone_method"||s.key.StartsWith("rh_")||s.key.StartsWith("bt_")))continue;
      if(s.key=="tone_method"){
         ChoiceRow(panel,s,"Mapping method",new[]{"Reinhard  ·  Default","Soft knee  ·  Brighter midtones","BT.2390","BT.2446  ·  Method A","BT.2446  ·  Brighter"});
         continue;
      }
      if(s.key.StartsWith("rh_")){
         if(vals["tone_method"]!=0)continue;
         if(s.key=="rh_y19")CurveEditor(panel);
         if(s.key!="rh_saturation")continue;
      }
      if(s.key=="exposure_ev")Section(panel,"General color adjustments","Applies to HDR and SDR videos");
      if(s.key=="cut_sensitivity")Section(panel,"Scene cuts","Applies to HDR and SDR videos");
      if(s.key.StartsWith("bt_")&&vals["tone_method"]!=2)continue;
      if(s.key=="bt_source"){
         ChoiceRow(panel,s,"Source peak",new[]{"Auto  ·  Mastering display","Prefer MaxCLL","1,000 nits","4,000 nits","10,000 nits"});
         peakText=new TextBlock{Text=peakInfo,TextWrapping=TextWrapping.Wrap,Foreground=Brush("#96E8D5"),FontSize=13,Margin=new Thickness(0,0,0,12)};
         panel.Children.Add(peakText);continue;
      }
      if(s.key=="bt_display"){
         ChoiceRow(panel,s,"SDR output curve",new[]{"BT.709  ·  Original","Display 2.4  ·  Brighter shadows"});
         continue;
      }
      if(s.key=="target_mbps"&&SelectedFormat.type=="MV-HEVC")continue;
      var opt=s;
      double scale=s.key=="target_mbps"?RateScale:1;
      var title=new TextBlock{Text=s.key=="target_mbps"&&CpuEncoder?"Bitrate before peak headroom (Mbps)":s.key=="quality"&&(!SelectedFormat.Packed||CpuEncoder)?"Encoder quality (CRF)":Label(s.key),FontWeight=FontWeights.SemiBold,FontSize=15};
      title.VerticalAlignment=VerticalAlignment.Center;
      var slide=new Slider{Minimum=s.minimum*scale,Maximum=s.maximum*scale,Value=vals[s.key]*scale,TickFrequency=s.step*scale,SmallChange=s.step*scale,LargeChange=s.step*3*scale,IsSnapToTickEnabled=true,IsMoveToPointEnabled=true,Margin=new Thickness(0,6,3,2),ToolTip="Use arrow keys to adjust in steps of "+S(s.step*scale)};
      slide.ValueChanged+=(o,e)=>{double v=Math.Round(slide.Value,4);vals[opt.key]=v/scale;Summary();if(index==0&&opt.key!="cut_sensitivity")Schedule();};
      var help=new TextBlock{Text=CpuEncoder&&s.key=="target_mbps"?"The bitrate ceiling adds "+(RateScale==1?"1":"4")+" Mbps of headroom.":(!SelectedFormat.Packed||CpuEncoder)&&s.key=="quality"?"Lower CRF values increase quality and file size.":!SelectedFormat.Packed&&s.key=="target_mbps"?"Half the target plus peak headroom sets the cap per eye, up to 20 Mbps.":s.tip,Foreground=Brush("#AFBFD3"),TextWrapping=TextWrapping.Wrap,FontSize=13,Margin=new Thickness(0,0,0,18)};
      var val=NumberEditor(slide,title.Text,help,slide.TickFrequency,v=>slide.Value=v);
      var row=new DockPanel();DockPanel.SetDock(val,Dock.Right);row.Children.Add(val);row.Children.Add(title);panel.Children.Add(row);
      panel.Children.Add(slide);panel.Children.Add(help);
    }
 }
 void Import(Dictionary<string,double> imported,bool preferences=false){
    if(imported!=null&&!imported.ContainsKey("bt_saturation")){
       if(imported.ContainsKey("tone_method")&&imported["tone_method"]==2){
          imported["bt_saturation"]=imported.ContainsKey("saturation")?imported["saturation"]:1;
          imported["saturation"]=1;
       }else{
          foreach(var s in stages[0].settings.Where(v=>v.key.StartsWith("bt_")))imported[s.key]=s.value;
       }
    }
    ReadCurve(imported,preferences);
    foreach(var a in stages)foreach(var s in a.settings){
       double value;
       if(imported!=null&&(s.key=="vr_edge"||s.key=="vr_fov"||s.key=="hair_assist"||s.key=="v10_depth"||(a.step=="scan"&&s.key!="cut_sensitivity"))&&!imported.ContainsKey(s.key))imported[s.key]=s.value;
       if(imported==null||!imported.TryGetValue(s.key,out value)||double.IsNaN(value)||value<s.minimum||value>s.maximum||Math.Abs((value-s.minimum)/s.step-Math.Round((value-s.minimum)/s.step))>.0001)
          throw new InvalidDataException("Invalid setting: "+s.key);
    }
    foreach(var key in vals.Keys.ToArray())vals[key]=imported[key];
    StageView(stageIndex);Summary();Schedule();
 }
 void Preset(bool write) {
    try {
      if(write){
        var save=new Microsoft.Win32.SaveFileDialog{FileName="Stereo preset.json",Filter="Stereo preset|*.json"};
        if(save.ShowDialog(w)==true)File.WriteAllText(save.FileName,Json().Serialize(vals));
      }else{
        var open=new Microsoft.Win32.OpenFileDialog{Filter="Stereo preset|*.json"};
        if(open.ShowDialog(w)==true)Import(Json().Deserialize<Dictionary<string,double>>(File.ReadAllText(open.FileName)));
      }
    }catch(Exception ex){Say(ex.Message);}
 }
 static BitmapImage Decode(byte[] data){
    var img=new BitmapImage();using(var ms=new MemoryStream(data)){img.BeginInit();img.CacheOption=BitmapCacheOption.OnLoad;img.StreamSource=ms;img.EndInit();}img.Freeze();return img;
 }
 BitmapSource pair,comparison,original,depthMap,quad,unfiltered;
 string batchMode="";
 string batchName="",batchFile="",seenPart="",reference="";
 void Reference(string path){
    reference="";original=depthMap=quad=unfiltered=null;
    if(batchMode=="anaglyph"&&File.Exists(batchFile)){
       string eyes=Path.Combine(Path.GetDirectoryName(batchFile),"last-eyes.jpg");
       if(File.Exists(eyes))unfiltered=Decode(File.ReadAllBytes(eyes));
    }
    bool haveEyes=batchMode!="anaglyph"||unfiltered!=null;
    R("Left").IsEnabled=R("Right").IsEnabled=haveEyes;
    if(!haveEyes)R("Packed").IsChecked=true;
    if(File.Exists(path)&&pair!=null){
       var image=Decode(File.ReadAllBytes(path));
       int h=image.PixelHeight/2;
       original=new CroppedBitmap(image,new Int32Rect(0,0,image.PixelWidth,h));
       depthMap=new CroppedBitmap(image,new Int32Rect(0,h,image.PixelWidth,h));
       reference=path;
    }
    foreach(var name in new[]{"Original","DepthMap","Compare"}){
       R(name).IsEnabled=original!=null&&(name!="Compare"||haveEyes);
       if(!R(name).IsEnabled&&R(name).IsChecked==true)R(haveEyes?"Left":"Packed").IsChecked=true;
    }
 }
 BitmapSource Compare(){
    if(original==null||pair==null)return null;
    if(quad!=null)return quad;
    var drawing=new DrawingVisual();
    var images=new[]{original,depthMap,Eye(false),Eye(true)};
    var names=new[]{"Source","Depth   ·   lighter is closer","Left eye","Right eye"};
    using(var dc=drawing.RenderOpen()){
       dc.DrawRectangle(Brush("#10151D"),null,new Rect(0,0,1936,1184));
       for(int i=0;i<4;i++){
          int x=8+964*(i%2),y=4+590*(i/2);
          var label=new FormattedText(names[i],CultureInfo.CurrentCulture,FlowDirection.LeftToRight,new Typeface("Segoe UI Semibold"),26,Brush("#91F2DA"),1.0);
          dc.DrawText(label,new Point(x+5,y+3));
          dc.DrawImage(images[i],batchMode=="vr360"?new Rect(x,y+73,956,478):i>=2&&batchMode=="vr180"?new Rect(x+209,y+43,538,538):new Rect(x,y+43,956,538));
       }
    }
    var frame=new RenderTargetBitmap(1936,1184,96,96,PixelFormats.Pbgra32);
    frame.Render(drawing);frame.Freeze();quad=frame;return frame;
 }
 bool loadingFrame;
 void ShowSheet(string path){
    if(!File.Exists(path))return;
    try{comparison=Decode(File.ReadAllBytes(path));sheet=path;R("Stages").IsEnabled=true;if(pair==null)R("Stages").IsChecked=true;DrawBatch();}
    catch(Exception ex){T("SheetInfo").Text=ex.Message;}
 }
 BitmapSource Eye(bool right){
    var source=batchMode=="anaglyph"?unfiltered:pair;
    if(source==null)return null;
    bool stacked=batchMode=="top_bottom";
    int width=stacked?source.PixelWidth:source.PixelWidth/2;
    int height=stacked?source.PixelHeight/2:source.PixelHeight;
    var half=new CroppedBitmap(source,new Int32Rect(right&&!stacked?width:0,right&&stacked?height:0,width,height));
    if(batchMode=="vr180"||width*9==height*16)return half;
    return new TransformedBitmap(half,stacked?new ScaleTransform(1,2):new ScaleTransform(2,1));
 }
 void DrawBatch(){
    R("Packed").Content=batchMode=="anaglyph"?"Anaglyph":batchMode=="top_bottom"?"Top and bottom":"Side by side";
    var img=R("Compare").IsChecked==true?Compare():R("Original").IsChecked==true?original:
       R("DepthMap").IsChecked==true?depthMap:R("Stages").IsChecked==true?comparison:
       R("Packed").IsChecked==true?pair:Eye(R("Right").IsChecked==true);
    Q<Image>("Sheet").Source=img;T("SheetEmpty").Visibility=img==null?Visibility.Visible:Visibility.Collapsed;
    B("ViewSheet").IsEnabled=img!=null;
    T("SheetInfo").Text=img==null?"":batchName+"    ·    "+Path.GetFileName(lastSource);
    if(String.IsNullOrWhiteSpace(F("Source").Text)&&pair!=null){
       T("FrameTitle").Text="Latest batch";Q<Image>("Frame").Source=Eye(false);
       Q<StackPanel>("Blank").Visibility=Visibility.Collapsed;
       T("Info").Text=batchName+"    ·    Left eye";
    }
 }
 async void Watch(string folder,string movie){
    if(loadingFrame||!File.Exists(Python)||running)return;
    loadingFrame=true;
    try{
       string part=Directory.GetFiles(folder,"part-*.mkv").OrderBy(x=>x).LastOrDefault();
       if(part==null||part==seenPart)return;
       string engine=Runtime;
       await Invoke(Request("batch"),d=>{
         if(engine!=Runtime||running)return;
         pair=Decode(Convert.FromBase64String(Get(d,"batchFrame")));
         batchName=Get(d,"batchName");batchMode=Get(d,"batchMode");seenPart=part;lastSource=movie;
         batchFile="";sheet="";comparison=null;Reference("");R("Stages").IsEnabled=false;
         if(R("Stages").IsChecked==true)R("Left").IsChecked=true;DrawBatch();
       });
    }catch(Exception ex){T("SheetInfo").Text=ex.Message;}
    finally{loadingFrame=false;}
 }
 void Enlarge(){
    var image=Q<Image>("Sheet").Source;
    if(image==null)return;
    var viewer=new Window{Title=T("SheetInfo").Text,Owner=w,WindowState=WindowState.Maximized,Background=Brush("#070B10"),Content=new Image{Source=image,Stretch=Stretch.Uniform}};
    DarkCaption(viewer);
    viewer.KeyDown+=(o,e)=>{if(e.Key==System.Windows.Input.Key.Escape)viewer.Close();};
    viewer.ShowDialog();
 }
 void Browse(string name) {
    using(var f=new Forms.FolderBrowserDialog()){
       f.Description=name=="Runtime"?"Select an existing render engine or an empty folder for automatic setup":"Choose a folder for the 3D video";
       if(Directory.Exists(F(name).Text))f.SelectedPath=F(name).Text;
       if(f.ShowDialog()==Forms.DialogResult.OK){
         F(name).Text=f.SelectedPath;
         if(name=="Runtime"){Check();Schedule();}
       }
    }
 }
 static void Open(string path){if(File.Exists(path)||Directory.Exists(path))Process.Start(new ProcessStartInfo(path){UseShellExecute=true});}
 void FilePick(){
    var d=new Microsoft.Win32.OpenFileDialog{Filter="2D video|*.mkv;*.mp4;*.m4v;*.mov;*.avi;*.webm"};
    if(d.ShowDialog(w)==true)F("Source").Text=d.FileName;
 }
 int Offset(){
    if(R("Full").IsChecked==true)return 0;
    string v=F("Start").Text.Trim();int x;
    if(int.TryParse(v,out x)&&x>=0&&x<=604800)return x;
    TimeSpan ts;
    if(TimeSpan.TryParseExact(v,new string[]{@"hh\:mm\:ss",@"h\:mm\:ss",@"mm\:ss"},CultureInfo.InvariantCulture,out ts))return (int)ts.TotalSeconds;
    throw new ArgumentException("Use HH:MM:SS or a number of seconds for the start time.");
 }
 D Request(string action) {
    var d=new D{{"action",action},{"runtime",Runtime},{"source",F("Source").Text.Trim().Trim('"')},{"folder",F("Dest").Text.Trim().Trim('"')},{"output_name",OutputName()},{"settings",new Dictionary<string,double>(vals)},{"audio",Menu("AudioMode").SelectedItem}};
    if(SelectedFormat.Packed||action=="prefs")d["encoder"]=EncoderKey;
    if((action=="render"||action=="checkpoint")&&PreserveHdr){d["preserve_hdr"]=true;d["encoder"]="x265";}
    if(subIndex==-2)d["subtitle_file"]=subtitleFile;
    d["audio_index"]=audioIndex;d["subtitle_index"]=subIndex==-2?-1:subIndex;d["subtitle_depth"]=Menu("SubDepth").SelectedIndex-12;
    d["resolution"]=SelectedFormat.key;
    if(SelectedFormat.VR360&&action!="prefs"){
       d["encoder"]="nvenc";d["native_4k"]=true;
       d.Remove("subtitle_file");d["subtitle_index"]=-1;d["subtitle_depth"]=0;
    }
    if(SelectedFormat.UHD)d["native_4k"]=UseNative;
    if(SelectedFormat.UHD&&CanvasMode=="NativeFast")d["native_4k_fast"]=true;
    if(action=="prefs"){
       SaveOutputMenus();
       d["encoder"]=normalEncoder;d["audio"]=normalAudio;
       d["vrEncoder"]=vrEncoder;d["vrAudio"]=vrAudio;
       if(SelectedFormat.VR360)d["beforeSphere"]=restoreAfterSphere;
       d["canvasMode"]=CanvasMode;d["autoName"]=autoName;
    }
    if(action=="render"||action=="checkpoint"||action=="inspect")d["start"]=Offset();
    if(action=="render"||action=="checkpoint"){
       int n=0;
       if(R("Preview").IsChecked==true&&(!int.TryParse(F("Length").Text,out n)||n<1||n>86400))throw new ArgumentException("Choose a preview length of 1 to 86,400 seconds.");
       d["length"]=n;d["pause"]=pause;
       if(action=="render"&&sourceFPS>0){
          double available=Math.Max(0,sourceSeconds-Offset());
          double seconds=n>0?(available>0?Math.Min(n,available):n):available;
          d["frame_hint"]=Math.Round(seconds*sourceFPS);
       }
       if(Get(d,"source")!=""&&(Get(d,"output_name")==""||Get(d,"output_name").IndexOfAny(Path.GetInvalidFileNameChars())>=0))
          throw new ArgumentException("Enter a filename without a folder path or choose Auto.");
    }
    return d;
 }
 // Run Python off the UI thread. Paths and settings travel over stdin, never via a shell.
 async Task Invoke(D request,Action<D> receive){
    var psi=new ProcessStartInfo(Python,"-X utf8 -u \""+bridge+"\""){WorkingDirectory=home,UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
    foreach(string k in new[]{"PYTHONPATH","PYTHONHOME","PYTHONOPTIMIZE","VIRTUAL_ENV"})psi.EnvironmentVariables.Remove(k);
    psi.EnvironmentVariables["PYTHONUTF8"]="1";psi.EnvironmentVariables["PYTHONNOUSERSITE"]="1";
    string payload=Json().Serialize(request);
    await Task.Run(()=>{
       using(var p=Process.Start(psi)){
          var err=p.StandardError.ReadToEndAsync();
          var bytes=new UTF8Encoding(false).GetBytes(payload+"\n");p.StandardInput.BaseStream.Write(bytes,0,bytes.Length);p.StandardInput.Close();
          bool any=false;string s;
          while((s=p.StandardOutput.ReadLine())!=null){
             if(!s.StartsWith("@"))continue;
             var obj=Json().Deserialize<D>(s.Substring(1));
             if(obj.ContainsKey("error"))throw new Exception(Get(obj,"error"));
             any=true;w.Dispatcher.Invoke(new Action(()=>receive(obj)));
          }
          p.WaitForExit();string info=err.Result;
          if(p.ExitCode!=0||!any)throw new Exception(info.Length>1100?info.Substring(info.Length-1100):info.Length>0?info:"The worker returned no result.");
       }
    });
 }
 async void Check(){
    if(checking||running)return;
    checking=true;ready=false;
    T("Readiness").Text="Checking system…"; F("Report").Text="Checking Python, models, CUDA and NVENC…";Update();
    try {
      if(!File.Exists(Python))throw new Exception("Choose Auto-install dependencies to set up a new engine, or select an existing engine folder.\n\nExpected "+Python);
      if(!File.Exists(bridge)||!File.Exists(Path.Combine(home,"renderer","pipeline.py")))throw new Exception("Keep the Studio and renderer folders beside the application.");
      await Invoke(Request("check"),d=>{ready=(bool)d["valid"]; F("Report").Text=Get(d,"report");});
    } catch(Exception ex){F("Report").Text=ex.Message;}
    T("Readiness").Text=ready?"System ready":"Setup required";checking=false;Summary();Update();
 }
 void Schedule(){
    if(initial)return;
    peakInfo=File.Exists(F("Source").Text.Trim().Trim('"'))?"Checking source peaks…":"Choose an HDR source to see detected peaks.";
    if(peakText!=null)peakText.Text=peakInfo;
    inspectNo++;validVideo=false;sourceFPS=0;Summary();debounce.Stop();
    Q<Image>("Frame").Source=null;T("FrameTitle").Text="Source frame";Q<StackPanel>("Blank").Visibility=Visibility.Visible;
    T("Info").Text="Choose a source to inspect its timing and audio.";
    if(File.Exists(F("Source").Text.Trim().Trim('"'))&&File.Exists(Python)){debounce.Start();T("Info").Text="Reading source frame…";}
    DrawBatch();Update();
 }
 string projection="",restoreAfterSphere="";
 double sourceAspect;
 bool detectProjection=true;
 void ReadProjection(D result){
    sourceAspect=Convert.ToDouble(result["aspect"]);
    projection=Get(result,"panorama");
    T("PanoramaNote").Visibility=projection=="360"?Visibility.Visible:Visibility.Collapsed;
    if(!detectProjection)return;
    detectProjection=false;
    if(projection=="360"&&SelectedFormat.VR360&&restoreAfterSphere=="")restoreAfterSphere="1080p";
    if(projection=="360"&&!SelectedFormat.VR360){
       restoreAfterSphere=SelectedFormat.key;
       SelectProfile("4K-vr360");
    }
 }
 void SourceChanged(){
    sourceTransfer="";sourceHdr10=false;validVideo=false;
    projection="";sourceAspect=0;detectProjection=true;
    T("PanoramaNote").Visibility=Visibility.Collapsed;
    if(SelectedFormat.VR360&&restoreAfterSphere!="")SelectProfile(restoreAfterSphere);
    restoreAfterSphere="";
 }
 async void Inspect(){
    debounce.Stop();int serial=inspectNo;
    try{
      await Invoke(Request("inspect"),d=>{
        if(serial!=inspectNo)return;
        Q<Image>("Frame").Source=Decode(Convert.FromBase64String(Get(d,"thumb")));Q<StackPanel>("Blank").Visibility=Visibility.Collapsed;
        Q<Image>("GradeImage").Source=Q<Image>("Frame").Source;
        Q<StackPanel>("GradeSample").Visibility=stageIndex==0?Visibility.Visible:Visibility.Collapsed;
        bool wasHdr=Get(d,"transfer")!="SDR"&&!SelectedFormat.VR360;
        ReadProjection(d);
        if(wasHdr&&SelectedFormat.VR360){Schedule();return;}
        FillTracks(d);
        var duration=TimeSpan.FromSeconds(Convert.ToDouble(d["duration"]));
        string color=Get(d,"transfer"),rate=Get(d,"mbps");
        bool changed=sourceTransfer!=color||sourceHdr10!=(bool)d["hdr10"];
        sourceTransfer=color;sourceHdr10=(bool)d["hdr10"];
        if(changed&&(stageIndex==0||stageIndex==7))StageView(stageIndex);
        string master=Get(d,"mastering"),cll=Get(d,"cll");
        peakInfo=color=="SDR"?"SDR source. HDR mapping is bypassed. General color adjustments still apply.":
            "Using "+Get(d,"peak")+" nits   ·   "+color+
            (master=="0"?"":"   ·   Mastering "+master+" nits")+(cll=="0"?"":"   ·   MaxCLL "+cll+" nits")+
            (master=="0"&&cll=="0"?"   ·   No peak metadata":"");
        if(peakText!=null)peakText.Text=peakInfo;
        string bitrate=rate=="0"?"Bitrate unknown":rate+" Mbps"+((bool)d["combined"]?" total":"");
        T("Info").Text=Get(d,"width")+" × "+Get(d,"height")+"   ·   "+Get(d,"rate")+" fps   ·   "+duration.ToString(@"hh\:mm\:ss")+"   ·   "+(Menu("AudioTrack").Items.Count>1?Menu("AudioTrack").Items.Count+" audio tracks":Get(d,"audio").ToUpperInvariant())
          +"\n"+Get(d,"codec").ToUpperInvariant()+"   ·   "+bitrate+"   ·   "+(color=="SDR"?"SDR":PreserveHdr?"HDR10 → HDR10":"HDR "+color+" → SDR");
        sourceWidth=Convert.ToInt32(d["width"]);sourceHeight=Convert.ToInt32(d["height"]);
        sourceSeconds=duration.TotalSeconds;sourceFPS=Convert.ToDouble(d["rate"]);validVideo=true;Summary();
      });
    }catch(Exception ex){if(serial==inspectNo)T("Info").Text=ex.Message;}
    Update();
 }
 bool Busy(){
    try{
       var p=Path.Combine(Runtime,"v9full","job.lock");if(!File.Exists(p))return false;
       using(var f=new FileStream(p,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){f.ReadByte();return false;}
    }catch(IOException){return true;}catch{return false;}
 }
 void Update(){
    if(initial)return;
    bool prev=R("Preview").IsChecked==true;
    Q<Grid>("Times").IsEnabled=prev;
    bool folder=Directory.Exists(F("Dest").Text.Trim().Trim('"'));
    B("Reveal").IsEnabled=folder;B("Engine").IsEnabled=B("Check").IsEnabled=!running&&!checking;
    B("Log").IsEnabled=File.Exists(logfile);
    Q<CheckBox>("IncludeMultiview").IsEnabled=!checking&&!running;
    B("Install").IsEnabled=installing?!stopSetup:!running&&!checking&&!Busy();
    if(installing){
       B("Run").IsEnabled=false;
       Set(stopSetup?"Stopping setup":"Installing dependencies","Open System to follow setup progress.",0);
       return;
    }
    if(running){
      B("Run").Content=stopping?"Pausing…":"Pause";B("Run").IsEnabled=!stopping;
      Set(stopping?"Pause requested  ·  Finishing this stage":message,Path.GetFileName(lastSource)+"    ·    "+S(percent)+"%",percent);
      if(currentStats!=null)ShowProgress(currentStats);
      return;
    }
    otherBusy=Busy();
    B("Run").Content=prev?"Render preview":"Render video";
    B("Run").IsEnabled=ready&&!otherBusy&&validVideo&&folder&&ProfileError()=="";
    if(otherBusy){
      try{
        string status=Path.Combine(Directory.GetParent(Runtime).FullName,"outputs","V9 Fast status.txt");
        if(File.Exists(status)&&DateTime.Now-File.GetLastWriteTime(status)<TimeSpan.FromMinutes(6)){
           var lines=File.ReadAllLines(status);
           if(lines.Length>=5&&Regex.IsMatch(lines[1],@"PID\s+\d+")){
             int pid=int.Parse(Regex.Match(lines[1],@"PID\s+(\d+)").Groups[1].Value);
             using(var p=Process.GetProcessById(pid)){if(!p.HasExited){
               var m=Regex.Match(lines[3],@"([\d.]+)%");
               double value=m.Success?double.Parse(m.Groups[1].Value,CultureInfo.InvariantCulture):0;
               logfile=Path.Combine(Runtime,"v9full","render.log");
               Watch(Path.Combine(Runtime,"v9full"),lines[0].Split('|')[0].Trim());
               Set("Rendering elsewhere   ·   "+lines[0].Split('|')[0].Trim()+"   ·   "+lines[3].Replace("   |   ","   ·   "),lines[4].Replace("   |   ","   ·   "),value);
               if(lines[3].StartsWith("Batch ")){
                 MonitorJob(pid);
                 if(externalStats!=null&&lines[3].StartsWith("Batch "+Get(externalStats,"batch")+" ")){
                   T("Status").Text=lines[0].Split('|')[0].Trim()+"   ·   "+Get(externalStats,"stageTitle")+"   ·   External render";
                   ShowProgress(externalStats);
                 }
               }
               return;
             }}
           }
        }
      }catch{}
      Set("Another V9 render is active","You can prepare a conversion now. Rendering becomes available when the current job finishes.",0);return;
    }
    if(ready&&validVideo&&folder&&ProfileError()=="")CheckResume();
    if(checking)Set("Checking the render engine","You can select your video while the system check runs.",0);
    else if(!ready)Set("Setup required","Open System to review dependencies and choose a render engine folder.",0);
    else if(message!="")Set(message,error,percent);
    else if(!validVideo||!folder)Set("Ready to configure",!validVideo?"Choose a source video or drop one onto the window.":"Choose an output folder for the new video.",0);
    else Set(prev?"Ready to render a preview":"Ready to render the full video","Saved checkpoints will resume automatically with matching settings.",0);
 }
 void Report(D e){
    if(e.ContainsKey("batchPercent")){currentStats=e;statsReceived=DateTime.UtcNow;}
    if(e.ContainsKey("stage")){
       string key=Get(e,"stage"),prefix=Get(e,"batch");
       Stage a=stages.FirstOrDefault(x=>x.step==key);
       message=(a!=null?StageTitle(a):key=="hair"?"Background-assisted hair mask":key=="vr180"?"Extending SBS 180 edges":key=="mux"?"Joining batches and adding audio":key=="verify"?"Verifying video and stereo markers":key=="sheet"?"Building comparison":"Checking dependencies")+"   ·   "+Path.GetFileName(lastSource);
    }
    if(e.ContainsKey("log"))logfile=Get(e,"log");
    if(e.ContainsKey("progress")){
       percent=Convert.ToDouble(e["progress"]);
       if(currentStats!=null)currentStats["progress"]=percent;
    }
    if(e.ContainsKey("sheet"))ShowSheet(Get(e,"sheet"));
    if(e.ContainsKey("batchFile")){
       batchFile=Get(e,"batchFile");batchName=Get(e,"batchName");
       bool first=pair==null;
       try{pair=Decode(File.ReadAllBytes(batchFile));batchMode=Get(e,"batchMode");Reference(Get(e,"reference"));if(first)R(batchMode=="anaglyph"?"Packed":"Left").IsChecked=true;DrawBatch();}catch(Exception ex){T("SheetInfo").Text=ex.Message;}
       Remember();
    }
    if(e.ContainsKey("previewError"))T("SheetInfo").Text=Get(e,"previewError");
    if(e.ContainsKey("done")){lastOutput=Get(e,"output");message="Conversion complete   ·   Verified";error=lastOutput;percent=100;}
    if(e.ContainsKey("paused")){message="Paused at a checkpoint";error="Render the same source, range and settings to resume.";}
    Update();
 }
 void Freeze(bool on){
    Q<StackPanel>("Form").IsEnabled=Q<Grid>("Page1").IsEnabled=!on;
    B("Tune").IsEnabled=Q<Border>("Formats").IsEnabled=!on;
 }
 async void Run(){
    if(running){
       try{File.WriteAllText(pause,"pause");stopping=true;Update();}catch(Exception ex){Say(ex.Message);}
       return;
    }
    if(Busy()){Update();return;}
    try{
       Directory.CreateDirectory(local);pause=Path.Combine(local,"pause-"+Guid.NewGuid().ToString("N"));
       var req=Request("render");
       currentStats=null;resumeKey="";resumable=false;
       running=true;Freeze(true);percent=0;lastSource=Get(req,"source");error="";message="Starting";logfile="";sheet="";
       pair=null;comparison=null;batchFile="";batchName="";batchMode="";Reference("");R("Stages").IsEnabled=false;R("Left").IsChecked=true;DrawBatch();
       Remember();Update();await Invoke(req,Report);
    }catch(Exception ex){message="Conversion stopped";error=ex.Message;Say(ex.Message);}
    finally{running=false;stopping=false;Freeze(false);resumeKey="";Update();}
 }
 void Remember(){
    try{
      Directory.CreateDirectory(local);
      var d=Request("prefs");d["preview"]=R("Preview").IsChecked==true;d["start"]=F("Start").Text;d["length"]=F("Length").Text;
      d["sheet"]=sheet;d["lastSource"]=lastSource;d["log"]=logfile;d["batchFile"]=batchFile;d["batchName"]=batchName;d["reference"]=reference;d["batchMode"]=batchMode;
      File.WriteAllText(prefs,Json().Serialize(d));
    }catch{}
 }
 void Restore(){
    F("Runtime").Text=Path.Combine(home,Directory.Exists(Path.Combine(home,"work","venv"))?"work":"runtime");
    if(!File.Exists(prefs))return;
    try{
      var d=Json().Deserialize<D>(File.ReadAllText(prefs));
      if(Directory.Exists(Get(d,"runtime")))F("Runtime").Text=Get(d,"runtime");
      F("Source").Text=Get(d,"source");F("Dest").Text=Get(d,"folder");
      F("Start").Text=Get(d,"start");F("Length").Text=Get(d,"length");
      R((bool)d["preview"]?"Preview":"Full").IsChecked=true;
      SelectProfile(Get(d,"resolution"));
      if(SelectedFormat.VR360)restoreAfterSphere=Get(d,"beforeSphere");
      RestoreCanvas(Get(d,"canvasMode"));
      autoName=!d.ContainsKey("autoName")||(bool)d["autoName"];
      if(!autoName)F("Label").Text=Get(d,"output_name");
      RefreshName();
      normalEncoder=Get(d,"encoder");normalAudio=Get(d,"audio");
      vrEncoder=Get(d,"vrEncoder");vrAudio=Get(d,"vrAudio");
      LoadOutputMenus(SelectedFormat.VR);
      if(d.ContainsKey("audio_index"))audioIndex=Convert.ToInt32(d["audio_index"]);
      if(d.ContainsKey("subtitle_index"))subIndex=Convert.ToInt32(d["subtitle_index"]);
      if(Get(d,"subtitle_file")!=""){subtitleFile=Get(d,"subtitle_file");subIndex=-2;}
      if(d.ContainsKey("subtitle_depth"))Menu("SubDepth").SelectedIndex=12+Convert.ToInt32(d["subtitle_depth"]);
      lastSource=Get(d,"lastSource");logfile=Get(d,"log");batchFile=Get(d,"batchFile");batchName=Get(d,"batchName");
      if(File.Exists(batchFile)){pair=Decode(File.ReadAllBytes(batchFile));batchMode=Get(d,"batchMode");}
      Reference(Get(d,"reference"));
      ShowSheet(Get(d,"sheet"));DrawBatch();
      Import(Json().Deserialize<Dictionary<string,double>>(Json().Serialize(d["settings"])),true);
    }catch{}
 }
 void Setup(){
    w=(Window)XamlReader.Parse(Resource("Window.xaml"));stages=Json().Deserialize<Stage[]>(Resource("settings.json"));
    string version=Assembly.GetExecutingAssembly().GetName().Version.ToString(3);
    w.Title="Stereo Studio   •   v"+version;
    T("VersionBadge").Text="v"+version;
    T("AboutVersion").Text="Version "+version+"   ·   Windows x64";
    DarkCaption(w);
    // Clicking the graph or a blank part of the panel need not move WPF focus.
    w.PreviewMouseDown+=(o,e)=>{
       var field=Keyboard.FocusedElement as NumberField;
       if(field!=null&&!field.IsMouseOver)Keyboard.ClearFocus();
    };
    {
       var area=SystemParameters.WorkArea;
       w.MinWidth=Math.Min(w.MinWidth,area.Width-10);w.MinHeight=Math.Min(w.MinHeight,area.Height-10);
       w.Width=Math.Min(w.Width,area.Width-10);w.Height=Math.Min(w.Height,area.Height-10);
       FitPreview(w.Height);
       w.SizeChanged+=(o,e)=>{if(e.HeightChanged)FitPreview(e.NewSize.Height);};
    }
    for(int i=0;i<5;i++){int ix=i;R("Nav"+i).Checked+=(o,e)=>Go(ix);}
    for(int i=0;i<stages.Length;i++){
       int k=i;var button=new RadioButton{Content=(i+1).ToString("00")+"     "+stages[i].name,GroupName="stages",Margin=new Thickness(0,1,0,1),Padding=new Thickness(10,10,6,10),IsChecked=i==stageIndex};
       button.Checked+=(o,e)=>StageView(k);Q<StackPanel>("StageList").Children.Add(button);
    }
    SetupTracks();BindProfiles();Defaults();StageView(stageIndex);
    B("Tune").Click+=(o,e)=>Tune();
    B("Save").Click+=(o,e)=>Preset(true);B("Load").Click+=(o,e)=>Preset(false);
    B("Reset").Click+=(o,e)=>{Defaults();StageView(stageIndex);Schedule();};
    B("Choose").Click+=(o,e)=>FilePick();B("Folder").Click+=(o,e)=>Browse("Dest");B("Engine").Click+=(o,e)=>Browse("Runtime");
    B("Install").Click+=(o,e)=>InstallDependencies();
    B("Check").Click+=(o,e)=>Check();B("Guide").Click+=(o,e)=>Open(Path.Combine(home,"Studio","Setup.txt"));
    B("Reveal").Click+=(o,e)=>Open(F("Dest").Text.Trim().Trim('"'));B("Log").Click+=(o,e)=>{if(Path.GetExtension(logfile)==".log")Open(logfile);};B("ViewSheet").Click+=(o,e)=>Enlarge();
    foreach(var name in new[]{"Left","Right","Packed","Stages","Compare","Original","DepthMap"})R(name).Checked+=(o,e)=>DrawBatch();
    B("Run").Click+=(o,e)=>Run();
    w.AllowDrop=true;
    w.PreviewDragOver+=(o,e)=>{e.Effects=(!running&&e.Data.GetDataPresent(DataFormats.FileDrop))?DragDropEffects.Copy:DragDropEffects.None;e.Handled=true;};
    w.PreviewDrop+=(o,e)=>{
       if(installing||running||!e.Data.GetDataPresent(DataFormats.FileDrop))return;
       foreach(var p in ((string[])e.Data.GetData(DataFormats.FileDrop)).OrderBy(f=>IsSubtitle(f))){
          if(Directory.Exists(p))F("Dest").Text=p;
          else if(IsSubtitle(p))SetSubtitle(p);
          else F("Source").Text=p;
       }
       Go(0);e.Handled=true;
    };
    Restore();
    Summary();
    refresh.Interval=TimeSpan.FromSeconds(2);refresh.Tick+=(o,e)=>Update();debounce.Interval=TimeSpan.FromMilliseconds(450);debounce.Tick+=(o,e)=>Inspect();
    B("AutoName").Click+=(o,e)=>{UseAutoName();message="";Update();};
    F("Label").TextChanged+=(o,e)=>{
       if(writingName)return;
       autoName=false;B("AutoName").IsEnabled=true;F("Label").ToolTip=OutputName();message="";Update();
    };
    F("Label").LostKeyboardFocus+=(o,e)=>{if(String.IsNullOrWhiteSpace(F("Label").Text))UseAutoName();else RefreshName();};
    F("Source").TextChanged+=(o,e)=>{SourceChanged();UseAutoName();audioIndex=0;subIndex=-1;subtitleFile="";FillTracks(null);Q<Image>("GradeImage").Source=null;Q<StackPanel>("GradeSample").Visibility=Visibility.Collapsed;};
    foreach(var name in new[]{"Source","Start"})F(name).TextChanged+=(o,e)=>{if(autoName)RefreshName();message="";Schedule();};
    foreach(var name in new[]{"Dest","Length"})F(name).TextChanged+=(o,e)=>{if(autoName)RefreshName();message="";Update();};
    foreach(var name in new[]{"Preview","Full"})R(name).Checked+=(o,e)=>{if(autoName)RefreshName();message="";Schedule();};
    w.Closing+=(o,e)=>{if(installing){e.Cancel=true;Say("Use Stop setup on System and wait for the current step to finish before closing.");}else if(running){e.Cancel=true;Say("Pause and wait for the current stage to finish before closing. You can minimize the window while rendering.");}else Remember();};
    initial=false;
    {w.Loaded+=(o,e)=>{refresh.Start();Check();Schedule();};}
 }
 void Tune(){
    Go(1);
    if(!SelectedFormat.VR)return;
    ((RadioButton)Q<StackPanel>("StageList").Children[Array.FindIndex(stages,x=>x.step=="encode")]).IsChecked=true;
    Q<ScrollViewer>("StageScroll").ScrollToBottom();
 }
 static bool IsSubtitle(string path){return new[]{".srt",".vtt",".ass",".ssa"}.Contains(Path.GetExtension(path).ToLowerInvariant());}
 void FitPreview(double height){
    double extra=T("FormatNote").Visibility==Visibility.Visible?0:24;
    Q<Border>("FrameBox").Height=Math.Max(125,Math.Min(187+extra,height-763));
 }
 [STAThread] public static int Main(string[] args){
   try{
     var app=new Application();var studio=new Studio();
     studio.Setup();
     int runtime=Array.IndexOf(args,"--runtime");
     if(runtime>=0){
        if(runtime+1>=args.Length||!File.Exists(Path.Combine(args[runtime+1],"venv","Scripts","python.exe")))
           throw new ArgumentException("Choose a Stereo Studio runtime folder containing the installed Python environment.");
        studio.F("Runtime").Text=Path.GetFullPath(args[runtime+1]);
     }
     if(args.Contains("--vr180")){
        studio.SelectProfile("4K-vr180");
        studio.Tune();
     }else if(args.Contains("--foreground")){
        studio.Go(1);
        ((RadioButton)studio.Q<StackPanel>("StageList").Children[3]).IsChecked=true;
     }else if(args.Contains("--preview"))studio.Go(2);
     return app.Run(studio.w);
   }catch(Exception ex){MessageBox.Show(ex.Message,"Stereo Studio");return 1;}
 }
}
