using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Input;
using System.Collections.Generic;

public partial class Studio {
 Setting[] Knots {get{return stages[0].settings.Where(s=>s.key.StartsWith("rh_y")).ToArray();}}
 static int Level(Setting s){return int.Parse(s.key.Substring(4));}
 int knotIndex=6;
 void ResetCurve(bool neutral){
    foreach(var s in Knots)vals[s.key]=neutral?Level(s):s.value;
    vals["rh_saturation"]=neutral?1:stages[0].settings.Single(s=>s.key=="rh_saturation").value;
    StageView(0);Schedule();
 }
 void ReadCurve(Dictionary<string,double> data,bool preferences){
    if(data==null)return;
    var points=Knots;
    if(!data.ContainsKey("rh_saturation")&&!points.Any(p=>data.ContainsKey(p.key))){
       double amount;
       if(!data.TryGetValue("hd_match",out amount))amount=0;
       if(amount<0||amount>100||amount!=Math.Floor(amount))throw new System.IO.InvalidDataException("Invalid legacy color grade.");
       // Upgrade a previously untouched session. Explicit presets retain neutral output.
       if(data.ContainsKey("tone_method")&&data["tone_method"]!=0)amount=100;
       if(preferences&&amount==0&&stages[0].settings.All(s=>s.key=="cut_sensitivity"||
          !data.ContainsKey(s.key)||data[s.key]==s.value))amount=100;
       foreach(var s in points)data[s.key]=Math.Round(Level(s)+(s.value-Level(s))*amount/100,2);
       data["rh_saturation"]=Math.Round(1-.135*amount/100,3,MidpointRounding.AwayFromZero);
    }
    double last=16;
    foreach(var s in points){
       double y;
       if(!data.TryGetValue(s.key,out y)||y<last)throw new System.IO.InvalidDataException("Invalid Reinhard curve.");
       last=y;
    }
    if(!data.ContainsKey("rh_saturation"))throw new System.IO.InvalidDataException("Missing Reinhard saturation.");
 }
 static void Section(StackPanel panel,string title,string scope){
    panel.Children.Add(new Border{Height=1,Background=Brush("#354559"),Margin=new Thickness(0,2,0,13)});
    var row=new WrapPanel{Margin=new Thickness(0,0,0,12)};
    row.Children.Add(new TextBlock{Text=title,FontWeight=FontWeights.SemiBold,FontSize=17,Foreground=Brush("#72E7D2"),Margin=new Thickness(0,0,13,0)});
    row.Children.Add(new TextBlock{Text=scope,FontSize=13,Foreground=Brush("#B6C6D9"),VerticalAlignment=VerticalAlignment.Center});
    panel.Children.Add(row);
 }
 // Shape-preserving cubic slopes, matching the renderer's PCHIP interpolation.
 static double Edge(double h,double k,double d,double e){
    return Math.Max(0,Math.Min(3*d,((2*h+k)*d-h*e)/(h+k)));
 }
 static double[] Slopes(double[] x,double[] y){
    int end=x.Length-1;
    var h=new double[end];var d=new double[end];var m=new double[end+1];
    for(int i=0;i<end;i++){h[i]=x[i+1]-x[i];d[i]=(y[i+1]-y[i])/h[i];}
    m[0]=Edge(h[0],h[1],d[0],d[1]);
    m[end]=Edge(h[end-1],h[end-2],d[end-1],d[end-2]);
    for(int i=1;i<end;i++){
       double a=2*h[i]+h[i-1],b=h[i]+2*h[i-1];
       if(d[i-1]>0&&d[i]>0)m[i]=(a+b)/(a/d[i-1]+b/d[i]);
    }
    return m;
 }
 void CurveEditor(StackPanel panel){
    var knots=Knots;
    var x=new[]{16.0}.Concat(knots.Select(s=>(double)Level(s))).Concat(new[]{235.0}).ToArray();
    var header=new DockPanel{Margin=new Thickness(0,3,0,7)};
    foreach(bool flat in new[]{false,true}){
       bool neutral=flat;
       var button=new Button{Content=neutral?"Neutral":"Reset curve",Margin=new Thickness(7,0,0,0),Padding=new Thickness(11,6,11,6),
          ToolTip=neutral?"Use a straight curve and Reinhard saturation of 1.":"Restore the default curve and Reinhard saturation of 0.865."};
       button.Click+=(o,e)=>ResetCurve(neutral);
       DockPanel.SetDock(button,Dock.Right);header.Children.Add(button);
    }
    header.Children.Add(new TextBlock{Text="Reinhard luma curve",FontWeight=FontWeights.SemiBold,FontSize=15,VerticalAlignment=VerticalAlignment.Center});
    panel.Children.Add(header);
    var graph=new Canvas{Height=152,Background=Brush("#101923"),ClipToBounds=true};
    panel.Children.Add(new Border{BorderBrush=Brush("#354559"),BorderThickness=new Thickness(1),CornerRadius=new CornerRadius(5),Child=graph});
    var line=new DockPanel{Margin=new Thickness(0,9,0,0)};
    var pick=new ComboBox{MinWidth=156,ItemsSource=knots.Select(s=>S(Level(s))+"  ·  "+(Level(s)<70?"Shadows":Level(s)<151?"Midtones":"Highlights")).ToArray(),SelectedIndex=knotIndex};
    var slider=new Slider{SmallChange=1,LargeChange=3,IsMoveToPointEnabled=true,VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(13,0,0,0)};
    System.Windows.Automation.AutomationProperties.SetName(pick,"Input luma");
    var hint=new TextBlock{Text="Drag a point, move the slider or type an output value. Each point stays between its neighbors. Black and white stay fixed at 16 and 235.",
       TextWrapping=TextWrapping.Wrap,FontSize=13,Foreground=Brush("#AFBFD3"),Margin=new Thickness(0,6,0,14)};
    Func<double,double,double,Point> pos=(v,y,width)=>new Point(10+(width-20)*(v-16)/219,142-132*(y-16)/219);
    Func<double[]> levels=()=>new[]{16.0}.Concat(knots.Select(s=>vals[s.key])).Concat(new[]{235.0}).ToArray();
    var accent=Brush("#59E3C4");var grid=Brush("#273648");var sel=Brush("#BCABFF");
    Action draw=()=>{
       double width=graph.ActualWidth;if(width<24)return;
       var y=levels();var m=Slopes(x,y);
       graph.Children.Clear();
       for(int i=1;i<4;i++){
          double gx=10+(width-20)*i/4,gy=10+132*i/4;
          graph.Children.Add(new Line{X1=gx,X2=gx,Y1=10,Y2=142,Stroke=grid});
          graph.Children.Add(new Line{X1=10,X2=width-10,Y1=gy,Y2=gy,Stroke=grid});
       }
       graph.Children.Add(new Line{X1=10,Y1=142,X2=width-10,Y2=10,Stroke=Brush("#8494AA"),StrokeDashArray=new DoubleCollection{4,4}});
       var path=new PathFigure{StartPoint=pos(16,16,width)};
       for(int i=1;i<x.Length;i++){
          double dx=(x[i]-x[i-1])/3;
          path.Segments.Add(new BezierSegment(pos(x[i-1]+dx,y[i-1]+dx*m[i-1],width),pos(x[i]-dx,y[i]-dx*m[i],width),pos(x[i],y[i],width),true));
       }
       graph.Children.Add(new Path{Data=new PathGeometry(new[]{path}),Stroke=accent,StrokeThickness=2});
       for(int i=1;i<x.Length-1;i++){
          bool chosen=i==knotIndex+1;double radius=chosen?6:4;
          var dot=new Ellipse{Width=radius*2,Height=radius*2,Fill=chosen?sel:graph.Background,Stroke=chosen?Brushes.White:accent,StrokeThickness=1.8,Cursor=Cursors.SizeNS};
          var p=pos(x[i],y[i],width);Canvas.SetLeft(dot,p.X-radius);Canvas.SetTop(dot,p.Y-radius);graph.Children.Add(dot);
       }
    };
    bool sync=false;
    Action<double> update=v=>{
       sync=true;slider.Value=v;sync=false;
       if(vals[knots[knotIndex].key]==v)return;
       vals[knots[knotIndex].key]=v;draw();Schedule();
    };
    slider.ValueChanged+=(o,e)=>{
       if(!sync)update(Math.Max(slider.Minimum,Math.Min(slider.Maximum,Math.Round(slider.Value))));
    };
    var output=NumberEditor(slider,"Output luma",hint,knots[0].step,update);
    DockPanel.SetDock(pick,Dock.Left);DockPanel.SetDock(output,Dock.Right);
    line.Children.Add(pick);line.Children.Add(output);line.Children.Add(slider);panel.Children.Add(line);
    panel.Children.Add(hint);
    Action select=()=>{
       sync=true;
       var y=levels();slider.Minimum=y[knotIndex];slider.Maximum=y[knotIndex+2];slider.Value=y[knotIndex+1];
       sync=false;output.RefreshValue();draw();
    };
    pick.SelectionChanged+=(o,e)=>{if(pick.SelectedIndex>=0){knotIndex=pick.SelectedIndex;select();}};
    graph.SizeChanged+=(o,e)=>draw();
    double start=0,baseY=0;
    graph.MouseLeftButtonDown+=(o,e)=>{
       var p=e.GetPosition(graph);var y=levels();double best=15;int hit=-1;
       for(int i=1;i<x.Length-1;i++){
          double dist=(p-pos(x[i],y[i],graph.ActualWidth)).Length;
          if(dist<best){best=dist;hit=i-1;}
       }
       if(hit<0)return;
       slider.Focus();pick.SelectedIndex=hit;start=p.Y;baseY=slider.Value;graph.CaptureMouse();e.Handled=true;
    };
    graph.MouseMove+=(o,e)=>{if(graph.IsMouseCaptured&&e.LeftButton==MouseButtonState.Pressed)
       slider.Value=Math.Round(baseY+(start-e.GetPosition(graph).Y)*219/132);};
    graph.MouseLeftButtonUp+=(o,e)=>graph.ReleaseMouseCapture();
    select();
 }
}
