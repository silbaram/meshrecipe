using System;
using System.IO;
using System.Linq;
using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Profiling;
using UnityEngine.Rendering;
using Unity.Profiling;
using System.Runtime.InteropServices;

public class MeshRecipeRunner : MonoBehaviour {
    [Serializable] public class Row { public int copies, frames, lod, resolution_x=1920, resolution_y=1080; public string mode; public double fps, p95_ms, draws, graphics_memory_mib, video_local_mib; public double[] frame_ms; }
    [Serializable] public class Quality { public int view, lod; public double iou, mae, inner_loss, changed_fraction; public bool passed; }
    [Serializable] public class Checks {
        public bool prefab_passed, bounds_passed, axis_passed, lod_roundtrip_passed, pivots_passed, colliders_passed, restored_passed, quality_passed;
        public int pivots, colliders; public int[] lod_order, native_lod_order; public float[] source_to_unity_sign, bounds_min, bounds_max;
        public float max_pose_error; public string[] adjustments;
        public List<Quality> images=new List<Quality>();
    }
    [Serializable] public class Report {
        public string engine="Unity", version, gpu, driver, renderer, pipeline="URP", source_manifest_sha256;
        public string setup="generated_prefab", recommended_mode;
        public int recommended_copies;
        public string status="running", memory_metric="DXGI IDXGIAdapter3 QueryVideoMemoryInfo LOCAL CurrentUsage for this process; sample end; graphics_memory_mib is a separate Unity driver allocation estimate", draw_metric="ProfilerRecorder Draw Calls Count; includes shadow passes";
        public int[] resolution=new[]{1920,1080}; public int vsync=0; public bool ray_tracing=false, dlss=false;
        public float lod_bias;
        public bool srp_batcher;
        public Checks checks=new Checks(); public List<Row> results=new List<Row>(); public List<string> errors=new List<string>();
    }
    class Part { public Mesh mesh; public Material[] materials; public Matrix4x4 matrix; }
    class DrawBatch { public Mesh mesh; public Material material; public int sub; public Matrix4x4[] matrices; public bool transparent; }
    MRConfig config; Report report=new Report(); Camera cam; RenderTexture target; GameObject floor, fleet;
    GameObject[] models=new GameObject[4]; List<Part>[] parts=new List<Part>[4];
    Dictionary<Material,Material> instancedMaterials=new Dictionary<Material,Material>();
    List<Matrix4x4> placements=new List<Matrix4x4>(); bool instanced; int activeLevel; string output;
    List<DrawBatch> drawBatches=new List<DrawBatch>();
    float radius; Vector3 center,sign; Light sun; ProfilerRecorder draws;
    double startTime; bool completed;
    [DllImport("MeshRecipeDxgi",CallingConvention=CallingConvention.Cdecl,CharSet=CharSet.Unicode,ExactSpelling=true)]
    static extern long mr_gpu_local_usage_for(string gpu);
    double LocalMiB() {
        try {
            long bytes=mr_gpu_local_usage_for(report.gpu);
            return bytes<0 ? -1.0 : bytes/1048576.0;
        } catch (DllNotFoundException) { return -1; }
          catch (EntryPointNotFoundException) { return -1; }
    }

    void Awake() {
        Application.runInBackground=true; QualitySettings.vSyncCount=0; Application.targetFrameRate=-1;QualitySettings.lodBias=1;QualitySettings.maximumLODLevel=0;
        QualitySettings.antiAliasing=0;
        Application.logMessageReceived+=(message,trace,type)=> { if(type==LogType.Error||type==LogType.Exception) { report.errors.Add(message+"\n"+trace); } };
    }
    void Update() {
        if(completed || startTime<=0) return;
        if(report.errors.Count>0) Fail("Player error during verification");
        else if(Time.realtimeSinceStartupAsDouble-startTime>900) Fail("Verification timeout");
    }
    IEnumerator Start() {
        startTime=Time.realtimeSinceStartupAsDouble;
        config=MRData.Load(); output=config.results_root; Directory.CreateDirectory(output);
        report.version=Application.unityVersion; report.gpu=SystemInfo.graphicsDeviceName; report.driver=SystemInfo.graphicsDeviceVersion;
        report.lod_bias=QualitySettings.lodBias;
        report.recommended_mode=config.recommended_mode;report.recommended_copies=config.recommended_copies;
        report.renderer=SystemInfo.graphicsDeviceType.ToString(); report.source_manifest_sha256=config.source_manifest_sha256;
        Save();
        if(SystemInfo.graphicsDeviceType==GraphicsDeviceType.Null || !SystemInfo.supportsInstancing) { Fail("A graphics device with GPU instancing is required"); yield break; }
        Debug.Log("Actual GPU: "+report.gpu+" | "+output);
        radius=config.radius;
        for(int i=0;i<4;i++) models[i]=Resources.Load<GameObject>(MRData.Generated+"LOD"+i);
        if(models.Any(x=>!x)) { Fail("Missing LOD prefabs"); yield break; }
        var prefab=Resources.Load<GameObject>(MRData.Recommended);
        var validation=Resources.Load<GameObject>(MRData.Rig);
        if(!prefab || !validation) { Fail("Generated placement or validation prefab missing"); yield break; }
        var placement=prefab.GetComponentsInChildren<MeshRenderer>();
        var placementsLOD=prefab.GetComponent<LODGroup>();
        bool useLOD=config.recommended_mode!="base";
        bool useInstancing=config.recommended_mode=="combined" && config.recommended_copies>1;
        report.checks.prefab_passed=(useLOD?placementsLOD&&placementsLOD.lodCount==config.levels.Length:!placementsLOD)
            && placement.Length==models.Take(useLOD?models.Length:1).Sum(m=>m.GetComponentsInChildren<MeshRenderer>().Length)
            && prefab.GetComponentsInChildren<Collider>().Length==config.parts.colliders.Length
            && placement.All(r=>r.sharedMaterials.All(m=>m && m.enableInstancing==(useInstancing&&m.renderQueue<3000)));
        if(!report.checks.prefab_passed) { Fail("Generated prefab does not match the placement policy"); yield break; }
        foreach(var source in models) foreach(var renderer in source.GetComponentsInChildren<Renderer>(true)) foreach(var material in renderer.sharedMaterials) material.enableInstancing=false;
        var inspect=Instantiate(models[0]);
        try { sign=MRData.InferSigns(config,inspect); }
        catch(Exception e) { Fail(e.Message); }
        if(completed) yield break;
        center=Convert(config.center); report.checks.source_to_unity_sign=new[]{sign.x,sign.y,sign.z};
        var bounds=BoundsOf(inspect); report.checks.bounds_min=Array(bounds.min);report.checks.bounds_max=Array(bounds.max);
        report.checks.bounds_passed=Mathf.Abs(bounds.min.y-config.floor_y)<.002f && Mathf.Abs(bounds.center.y-center.y)<.02f && Mathf.Abs(bounds.size.magnitude*.5f-radius)<.08f;
        report.checks.axis_passed=Vector3.Distance(bounds.center,center)<Mathf.Max(.002f,radius*.02f);
        Destroy(inspect); yield return null;
        for(int l=0;l<4;l++) {
            var sample=Instantiate(models[l]); parts[l]=new List<Part>();
            foreach(var filter in sample.GetComponentsInChildren<MeshFilter>()) parts[l].Add(new Part { mesh=filter.sharedMesh,materials=filter.GetComponent<MeshRenderer>().sharedMaterials,matrix=sample.transform.worldToLocalMatrix*filter.transform.localToWorldMatrix });
            Destroy(sample);
        }
        MakeStudio(); yield return null;
        draws=ProfilerRecorder.StartNew(ProfilerCategory.Render,"Draw Calls Count",1);
        if(!draws.Valid) { Fail("Draw Calls Count profiler metric unavailable"); yield break; }
        report.checks.adjustments=new[]{"URP materials rebuilt; metallic B -> R, smoothness 1-G -> A", "Native LODGroup for ordinary meshes; explicit GPU instancing grouped by LOD; template LOD bias reset to 1", "Pivot hierarchy reconstructed from manifest; cylinders represented by 32-sided convex MeshCollider", "Native FBX coordinate signs inferred from named LOD0 bounds; placement and physics use generated prefabs", "Standalone Development Player, D3D11, URP SRP Batcher enabled, GPU resident drawer and dynamic batching disabled; explicit instancing only in its test modes"};
        yield return TestRawImport();
        yield return TestQuality();
        yield return TestPhysics();
        foreach(int n in new[]{1,10,50,100}) foreach(string mode in new[]{"base","lod","instanced","combined"}) {
            Arrange(n,mode); yield return Settle(1.2f,40);
            // URP applies the active pipeline asset during rendering. Inspect it after warm-up.
            report.srp_batcher=GraphicsSettings.useScriptableRenderPipelineBatching;
            if(!report.srp_batcher) {
                Fail("SRP Batcher is off. Regenerate the desktop project with the current PC pipeline asset.");
                yield break;
            }
            var times=new List<double>(); double totalDraws=0,begin=Time.realtimeSinceStartupAsDouble,prev=begin,now;
            do {
                yield return new WaitForEndOfFrame(); now=Time.realtimeSinceStartupAsDouble;
                times.Add((now-prev)*1000);prev=now; totalDraws+=draws.LastValue;
            } while(now-begin<2.0||times.Count<120);
            var samples=times.ToArray();
            times.Sort();
            var row=new Row { copies=n,mode=mode,lod=activeLevel,frames=times.Count,fps=times.Count/(now-begin),p95_ms=times[(int)Math.Ceiling(times.Count*.95)-1],draws=totalDraws/times.Count,graphics_memory_mib=Profiler.GetAllocatedMemoryForGraphicsDriver()/1048576.0,video_local_mib=LocalMiB() };
            report.results.Add(row); Debug.Log("MEASURE "+JsonUtility.ToJson(row));
            row.frame_ms=samples;
            if(n==1||n==100) { yield return new WaitForEndOfFrame(); Capture(mode+"_"+n+".png"); }
            Save();
        }
        ClearFleet();
        bool good=report.checks.prefab_passed&&report.checks.bounds_passed&&report.checks.axis_passed&&report.checks.lod_roundtrip_passed&&report.checks.pivots_passed&&report.checks.colliders_passed&&report.checks.restored_passed&&report.checks.quality_passed&&report.results.Count==16&&report.errors.Count==0;
        good &= report.results.All(row=>row.frames>=120 && row.p95_ms>0 && row.fps>0 && row.draws>0);
        report.status=!good?"failed":report.results.Any(row=>row.video_local_mib<0)?"passed_without_memory":"passed_after_automatic_setup";
        Save(); completed=true; draws.Dispose(); Application.Quit(good?0:1);
    }
    Vector3 Convert(float[] a)=>Vector3.Scale(MRData.Vec(a),sign);
    static float[] Array(Vector3 v)=>new[]{v.x,v.y,v.z};
    static Bounds BoundsOf(GameObject obj) { var rs=obj.GetComponentsInChildren<MeshRenderer>(); var b=rs[0].bounds; foreach(var r in rs)b.Encapsulate(r.bounds);return b; }
    void Save()=>File.WriteAllText(Path.Combine(output,"results.json"),JsonUtility.ToJson(report,true));
    void Fail(string reason) { report.errors.Add(reason);report.status="failed";if(output!=null)Save();completed=true;Application.Quit(1); }
    void MakeStudio() {
        target=new RenderTexture(1920,1080,24,RenderTextureFormat.ARGB32);target.antiAliasing=1;target.Create();
        cam=new GameObject("Camera").AddComponent<Camera>();cam.targetTexture=target;cam.clearFlags=CameraClearFlags.SolidColor;cam.backgroundColor=new Color(.56f,.63f,.72f,1);cam.nearClipPlane=.015f*radius;cam.farClipPlane=100*radius;cam.fieldOfView=42;
        sun=new GameObject("Key").AddComponent<Light>();sun.type=LightType.Directional;sun.intensity=1.65f;sun.color=new Color(1,.95f,.88f);sun.shadows=LightShadows.Hard;sun.transform.rotation=Quaternion.LookRotation(new Vector3(.55f,-1,-.42f));
        var fill=new GameObject("Fill").AddComponent<Light>();fill.type=LightType.Directional;fill.intensity=.78f;fill.color=new Color(.73f,.87f,1);fill.transform.rotation=Quaternion.LookRotation(new Vector3(-.8f,-.45f,.3f));
        RenderSettings.ambientMode=AmbientMode.Flat;RenderSettings.ambientLight=new Color(.6f,.65f,.72f)*.8f;
        floor=GameObject.CreatePrimitive(PrimitiveType.Plane);floor.name="Floor";floor.transform.localScale=Vector3.one*30*radius;floor.transform.position=new Vector3(0,-.002f*radius,0);Destroy(floor.GetComponent<Collider>());
        var fm=new Material(Shader.Find("Universal Render Pipeline/Lit"));fm.color=new Color(.19f,.21f,.25f);fm.SetFloat("_Smoothness",.1f);floor.GetComponent<Renderer>().sharedMaterial=fm;floor.GetComponent<Renderer>().shadowCastingMode=ShadowCastingMode.Off;
    }
    IEnumerator Settle(float seconds,int frames) { double until=Time.realtimeSinceStartupAsDouble+seconds;int count=0;while(Time.realtimeSinceStartupAsDouble<until||count<frames){yield return new WaitForEndOfFrame();count++;} }
    void ClearFleet() { instanced=false;if(fleet)Destroy(fleet);fleet=null;placements.Clear();drawBatches.Clear(); }
    void CameraOne(float distance) { cam.orthographic=false;cam.fieldOfView=42;cam.transform.position=center+new Vector3(0,.31f,1).normalized*distance*radius;cam.transform.LookAt(center); }
    int LevelForCamera() {
        float px=cam.orthographic?1080*radius/cam.orthographicSize:1080*radius/(Mathf.Tan(cam.fieldOfView*Mathf.Deg2Rad*.5f)*Mathf.Sqrt(Mathf.Max(.001f,(cam.transform.position-center).sqrMagnitude-radius*radius)));
        for(int i=0;i<3;i++)if(px>=config.levels[i].min_pixels)return i;return 3;
    }
    void Arrange(int n,string mode) {
        ClearFleet();fleet=new GameObject("Fleet");int cols=n==1?1:n==10?5:10,rows=n/cols;float tilt=n==1?.34f:.57f;
        Quaternion rot=Quaternion.Euler(0,-.59f*Mathf.Rad2Deg,0);
        for(int i=0;i<n;i++) { Vector3 p=new Vector3((i%cols-(cols-1)*.5f)*2.12f,0,(i/cols-(rows-1)*.5f)*3.3f)*radius+center-rot*center;placements.Add(Matrix4x4.TRS(p,rot,Vector3.one)); }
        if(n==1)CameraOne(2.85f);else { cam.orthographic=true;float h=Mathf.Max((rows-1)*3.3f*Mathf.Sin(tilt)+2.05f,cols*2.12f*9/16f)*1.07f;cam.orthographicSize=h*radius*.5f;cam.transform.position=center+new Vector3(0,Mathf.Sin(tilt),Mathf.Cos(tilt))*27*radius;cam.transform.LookAt(center); }
        activeLevel=mode=="lod"||mode=="combined"?LevelForCamera():0;
        instanced=mode=="instanced"||mode=="combined";
        if(instanced) foreach(var part in parts[activeLevel]) for(int sub=0;sub<part.mesh.subMeshCount;sub++) {
            var material=part.materials[sub];
            if(!instancedMaterials.TryGetValue(material,out var clone)) {clone=new Material(material);clone.enableInstancing=true;instancedMaterials[material]=clone;}
            var matrices=new Matrix4x4[placements.Count];for(int i=0;i<placements.Count;i++)matrices[i]=placements[i]*part.matrix;
            drawBatches.Add(new DrawBatch{mesh=part.mesh,material=clone,sub=sub,matrices=matrices,transparent=material.renderQueue>=3000});
        }
        if(!instanced) foreach(var matrix in placements) {
            var obj=new GameObject("Vehicle");obj.transform.SetParent(fleet.transform);obj.transform.SetPositionAndRotation(matrix.GetColumn(3),matrix.rotation);
            if(mode=="lod") {
                var group=obj.AddComponent<LODGroup>();var lods=new LOD[4];
                for(int l=0;l<4;l++){var child=Instantiate(models[l],obj.transform);lods[l]=new LOD(config.levels[l].min_pixels/1080f,child.GetComponentsInChildren<Renderer>());}
                group.SetLODs(lods);group.localReferencePoint=center;group.size=2*radius;group.fadeMode=LODFadeMode.None;
            } else Instantiate(models[0],obj.transform);
        }
    }
    void LateUpdate() {
        if(!instanced||cam==null)return;
        foreach(var batch in drawBatches) {
            if(batch.transparent) foreach(var matrix in batch.matrices) Graphics.DrawMesh(batch.mesh,matrix,batch.material,0,cam,batch.sub,null,ShadowCastingMode.On,true,null,LightProbeUsage.Off);
            else Graphics.DrawMeshInstanced(batch.mesh,batch.sub,batch.material,batch.matrices,batch.matrices.Length,null,ShadowCastingMode.On,true,0,cam,LightProbeUsage.Off);
        }
    }
    Color32[] Capture(string filename) {
        var prev=RenderTexture.active;RenderTexture.active=target;
        var image=new Texture2D(target.width,target.height,TextureFormat.RGBA32,false);image.ReadPixels(new Rect(0,0,target.width,target.height),0,0);image.Apply();
        var pixels=image.GetPixels32();if(filename!=null)File.WriteAllBytes(Path.Combine(output,filename),image.EncodeToPNG());Destroy(image);RenderTexture.active=prev;return pixels;
    }
    IEnumerator TestRawImport() {
        CameraOne(2.85f);var raw=Instantiate(Resources.Load<GameObject>(MRData.Generated+"RawLOD0"));yield return Settle(.25f,8);Capture("raw_fbx_before_material_setup.png");Destroy(raw);yield return null;
    }
    Quality Compare(Color32[] a,Color32[] b,int view,int lod) {
        long overlap=0,union=0,total=0,holes=0,changed=0;
        for(int i=0;i<a.Length;i++) {bool aa=a[i].a>=128,bb=b[i].a>=128;if(!aa&&!bb)continue;union++;if(aa&&bb){overlap++;int delta=Math.Abs(a[i].r-b[i].r)+Math.Abs(a[i].g-b[i].g)+Math.Abs(a[i].b-b[i].b);total+=delta;if(delta>150)changed++;}
            else if(aa&&i>1920*2&&i<a.Length-1920*2&&i%1920>2&&i%1920<1917&&a[i-2].a>=128&&a[i+2].a>=128&&a[i-3840].a>=128&&a[i+3840].a>=128)holes++;
        }
        var q=new Quality{view=view,lod=lod,iou=(double)overlap/Math.Max(1,union),mae=(double)total/Math.Max(1,765*overlap),inner_loss=(double)holes/Math.Max(1,union),changed_fraction=(double)changed/Math.Max(1,overlap)};
        q.passed=overlap>100&&q.iou>=new[]{1,.98,.96,.93}[lod]&&q.mae<=new[]{0,.04,.065,.09}[lod]&&q.inner_loss<=new[]{0,.001,.003,.006}[lod]&&q.changed_fraction<=new[]{0,.05,.08,.10}[lod];return q;
    }
    IEnumerator TestQuality() {
        ClearFleet();floor.SetActive(false);cam.backgroundColor=Color.clear;sun.shadows=LightShadows.None;
        var views=new[]{new Vector3(0,.33f,1),new Vector3(1,.22f,-.65f),new Vector3(-1,.7f,-1)};
        report.checks.quality_passed=true;
        for(int v=0;v<3;v++) {
            cam.orthographic=true;cam.orthographicSize=radius*1.2f;cam.transform.position=center+views[v].normalized*radius*5;cam.transform.LookAt(center);Color32[] reference=null;
            for(int l=0;l<4;l++) {var obj=Instantiate(models[l]);yield return Settle(.2f,8);var image=Capture($"quality_view{v}_lod{l}.png");if(l==0)reference=image;var quality=Compare(reference,image,v,l);report.checks.images.Add(quality);report.checks.quality_passed&=quality.passed;Destroy(obj);yield return null;}
        }
        var vehicle=Instantiate(Resources.Load<GameObject>(MRData.Rig));
        var entries=vehicle.GetComponent<LODGroup>().GetLODs();
        var order=new List<int>();var native=new List<int>();
        foreach(int l in new[]{0,1,2,3,2,1,0}) {
            float px=l==0?720:(config.levels[l-1].min_pixels+config.levels[l].min_pixels)*.5f;
            CameraOne(Mathf.Sqrt(1+Mathf.Pow(1080/Mathf.Tan(21*Mathf.Deg2Rad)/px,2)));
            yield return Settle(.15f,8);order.Add(LevelForCamera());
            int visible=-1;for(int j=0;j<4;j++)if(entries[j].renderers.Any(r=>r.isVisible))visible=visible<0?j:99;
            native.Add(visible);Capture("lod_roundtrip_"+order.Count+".png");
        }
        report.checks.lod_order=order.ToArray();report.checks.native_lod_order=native.ToArray();
        report.checks.lod_roundtrip_passed=order.SequenceEqual(new[]{0,1,2,3,2,1,0})&&native.SequenceEqual(new[]{0,1,2,3,2,1,0});
        Destroy(vehicle);yield return null;floor.SetActive(true);cam.backgroundColor=new Color(.56f,.63f,.72f,1);sun.shadows=LightShadows.Hard;Save();
    }
    Matrix4x4 Expected(string name,float angle,Dictionary<string,MRGroup> groups) {
        var m=Matrix4x4.identity;
        while(!string.IsNullOrEmpty(name)) {var g=groups[name];var p=Convert(g.center);var q=Quaternion.AngleAxis(angle*Mathf.Rad2Deg,Convert(g.axis));m=Matrix4x4.TRS(p,q,Vector3.one)*Matrix4x4.Translate(-p)*m;name=g.parent;}
        return m;
    }
    IEnumerator TestPhysics() {
        var model=Instantiate(Resources.Load<GameObject>(MRData.Rig));
        var transforms=model.GetComponentsInChildren<Transform>(true).ToDictionary(t=>t.name);
        var groups=config.parts.groups.ToDictionary(g=>g.name);
        var pivots=config.parts.groups.ToDictionary(g=>g.name,g=>transforms[MRData.Pivot(g)]);
        Transform Parent(string name)=>string.IsNullOrEmpty(name)?model.transform:pivots[name];
        bool good=true;
        foreach(var g in config.parts.groups) {
            var pivot=pivots[g.name];
            good&=pivot.parent==Parent(g.parent)&&Vector3.Distance(pivot.position,Convert(g.center))<.0001f;
        }
        var membership=config.parts.groups.SelectMany(g=>g.nodes.Select(n=>new {key=MRData.Key(n),g.name})).ToDictionary(x=>x.key,x=>x.name);
        var originals=new Dictionary<Transform,Matrix4x4>();
        var owners=new Dictionary<Transform,string>();
        for(int l=0;l<models.Length;l++) {
            var sample=Instantiate(models[l]);
            foreach(var r in sample.GetComponentsInChildren<MeshRenderer>()) {
                var piece=transforms[MRData.Piece(l,r.name)];
                membership.TryGetValue(MRData.Key(r.name),out string owner);
                good&=piece.parent==Parent(owner);
                owners.Add(piece,owner);
                originals.Add(piece,r.transform.localToWorldMatrix);
            }
            Destroy(sample);
        }
        good&=originals.Count==model.GetComponentsInChildren<MeshRenderer>().Length;
        var colliders=model.GetComponentsInChildren<Collider>();
        bool hits=colliders.Length==config.parts.colliders.Length,restored=true;
        float error=0;
        foreach(float angle in new[]{0f,.43f,0f}) {
            foreach(var g in config.parts.groups)pivots[g.name].localRotation=Quaternion.AngleAxis(angle*Mathf.Rad2Deg,Convert(g.axis));
            Physics.SyncTransforms();yield return new WaitForFixedUpdate();
            foreach(var pair in originals) {
                var expected=Expected(owners[pair.Key],angle,groups)*pair.Value;
                var actual=pair.Key.localToWorldMatrix;
                float delta=Vector3.Distance(expected.GetColumn(3),actual.GetColumn(3));
                error=Mathf.Max(error,delta);
                bool match=delta<.0001f;
                for(int axis=0;axis<3;axis++)
                    match&=Vector3.Distance(expected.GetColumn(axis),actual.GetColumn(axis))<.0001f*Mathf.Max(1,expected.GetColumn(axis).magnitude);
                good&=match;
                if(angle==0) restored&=match;
            }
            for(int i=0;i<config.parts.colliders.Length;i++) {
                var row=config.parts.colliders[i];
                var collider=transforms["Collider_"+i].GetComponent<Collider>();
                var point=Expected(row.group,angle,groups).MultiplyPoint3x4(Convert(row.center));
                hits&=collider&&collider.transform.parent==Parent(row.group)&&Physics.OverlapSphere(point,.0001f).Contains(collider);
            }
        }
        report.checks.pivots=pivots.Count;report.checks.colliders=colliders.Length;
        report.checks.pivots_passed=good&&pivots.Count==config.parts.groups.Length;
        report.checks.colliders_passed=hits;report.checks.restored_passed=restored;report.checks.max_pose_error=error;
        Destroy(model);yield return null;Save();
    }
    void OnDestroy(){if(draws.Valid)draws.Dispose();}
}
