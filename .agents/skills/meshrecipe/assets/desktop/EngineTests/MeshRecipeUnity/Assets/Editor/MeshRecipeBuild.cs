using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

public static class MeshRecipeBuild {
    const string Output = "Assets/MeshRecipeGenerated/";
    const string ResourcesDir = "Assets/Resources/"+MRData.Generated;
    const string TestScene = Output+"Verification.unity";
    [Serializable] class ImportLevel { public int lod, renderers, triangles, missing_materials, missing_albedo, missing_normal; public float[] bounds_min, bounds_max; public string[] material_names; }
    [Serializable] class ImportReport {
        public string engine, gpu, status, adjustments, source_manifest_sha256, prefab, recommended_mode;
        public int recommended_copies, lods, pivots, colliders;
        public ImportLevel[] raw_import;
    }

    // Only replace assets written by a previous generation. Move any artist
    // edits outside these two output directories before rebuilding.
    static string FileIndex(string dir) {
        using(var sha=SHA256.Create()) {
            return string.Join("\n",Directory.GetFiles(dir).Where(p=>!p.EndsWith(".meta") && Path.GetFileName(p)!=".meshrecipe")
                .OrderBy(p=>p,StringComparer.Ordinal)
                .Select(p=>BitConverter.ToString(sha.ComputeHash(File.ReadAllBytes(p)))+" "+Path.GetFileName(p)));
        }
    }
    static void PrepareFolder(string dir) {
        Directory.CreateDirectory(dir);
        string index=FileIndex(dir);
        if(index!="" && (!File.Exists(dir+".meshrecipe") || File.ReadAllText(dir+".meshrecipe")!=index))
            throw new IOException("Unexpected or edited generated assets in "+dir+". Move edits out before rebuilding.");
    }
    static Texture2D Texture(string relative, string channel, string key) {
        if(string.IsNullOrEmpty(relative)) return null;
        const string root="Assets/MeshRecipe/LOD0/";
        string source=Path.GetFullPath(root+relative);
        if(!source.StartsWith(Path.GetFullPath(root),StringComparison.OrdinalIgnoreCase) || !File.Exists(source))
            throw new IOException("Invalid texture binding: "+relative);
        // Work on copies. Original FBX files and image import settings remain unchanged.
        string path=Output+key+"_"+channel+Path.GetExtension(source);
        File.Copy(source,path,true);
        AssetDatabase.ImportAsset(path,ImportAssetOptions.ForceSynchronousImport);
        var importer=(TextureImporter)AssetImporter.GetAtPath(path);
        importer.textureType=channel=="normal"?TextureImporterType.NormalMap:TextureImporterType.Default;
        importer.sRGBTexture=channel=="albedo";
        importer.isReadable=channel=="mr";
        importer.textureCompression=TextureImporterCompression.Uncompressed;
        importer.mipmapEnabled=true;
        importer.SaveAndReimport();
        return AssetDatabase.LoadAssetAtPath<Texture2D>(path);
    }
    static Material MakeMaterial(MRMaterial source) {
        string key=MRData.Key(source.name);
        var shader=Shader.Find("Universal Render Pipeline/Lit");
        if(!shader) throw new InvalidOperationException("URP/Lit shader not installed");
        var material=new Material(shader);
        material.name=source.name;
        material.SetColor("_BaseColor",new Color(source.base_color[0],source.base_color[1],source.base_color[2],source.base_color[3]));
        material.SetFloat("_Metallic",source.metallic);
        material.SetFloat("_Smoothness",1-source.roughness);
        var albedo=Texture(source.albedo_path,"albedo",key);
        if(albedo) material.SetTexture("_BaseMap",albedo);
        var normal=Texture(source.normal_path,"normal",key);
        if(normal) { material.SetTexture("_BumpMap",normal); material.EnableKeyword("_NORMALMAP"); }
        var mr=Texture(source.mr_path,"mr",key);
        if(mr) {
            var pixels=mr.GetPixels32();
            for(int i=0;i<pixels.Length;i++) {
                byte metallic=(byte)Mathf.RoundToInt(pixels[i].b*Mathf.Clamp01(source.metallic));
                byte smooth=(byte)Mathf.RoundToInt(255-pixels[i].g*Mathf.Clamp01(source.roughness));
                pixels[i]=new Color32(metallic,0,0,smooth);
            }
            var packed=new Texture2D(mr.width,mr.height,TextureFormat.RGBA32,true,true);
            packed.SetPixels32(pixels); packed.Apply();
            string path=Output+key+"_metal_smooth.png";
            File.WriteAllBytes(path,packed.EncodeToPNG()); Object.DestroyImmediate(packed);
            AssetDatabase.ImportAsset(path,ImportAssetOptions.ForceSynchronousImport);
            var ti=(TextureImporter)AssetImporter.GetAtPath(path); ti.sRGBTexture=false; ti.textureCompression=TextureImporterCompression.Uncompressed; ti.SaveAndReimport();
            material.SetTexture("_MetallicGlossMap",AssetDatabase.LoadAssetAtPath<Texture2D>(path));
            material.EnableKeyword("_METALLICSPECGLOSSMAP"); material.SetFloat("_Metallic",1); material.SetFloat("_Smoothness",1);
        }
        material.SetFloat("_Cull",source.double_sided?0:2);
        if(source.emission.Any(x=>x>0)) { material.EnableKeyword("_EMISSION"); material.SetColor("_EmissionColor",new Color(source.emission[0],source.emission[1],source.emission[2])); }
        if(source.alpha_mode=="BLEND") {
            material.SetFloat("_Surface",1); material.SetFloat("_Blend",0); material.SetFloat("_ZWrite",0);
            material.SetFloat("_SrcBlend",(float)BlendMode.SrcAlpha); material.SetFloat("_DstBlend",(float)BlendMode.OneMinusSrcAlpha);
            material.EnableKeyword("_SURFACE_TYPE_TRANSPARENT"); material.renderQueue=3000;
        } else if(source.alpha_mode=="MASK") {
            material.SetFloat("_Cutoff",source.alpha_cutoff);
            material.SetFloat("_AlphaClip",1); material.EnableKeyword("_ALPHATEST_ON"); material.renderQueue=2450;
        }
        // Keep the instancing shader variant in the benchmark build.
        material.enableInstancing=true;
        AssetDatabase.CreateAsset(material,Output+key+".mat");
        return material;
    }
    static ImportLevel Inspect(GameObject asset,int lod) {
        var rs=asset.GetComponentsInChildren<MeshRenderer>(true); var ms=asset.GetComponentsInChildren<MeshFilter>(true);
        var bounds=rs[0].bounds; foreach(var r in rs) bounds.Encapsulate(r.bounds);
        var materials=rs.SelectMany(r=>r.sharedMaterials).Where(m=>m).Distinct().ToArray();
        return new ImportLevel { lod=lod, renderers=rs.Length,
            triangles=ms.Sum(m=>Enumerable.Range(0,m.sharedMesh.subMeshCount).Sum(i=>(int)m.sharedMesh.GetIndexCount(i)/3)),
            missing_materials=rs.Sum(r=>r.sharedMaterials.Count(m=>!m)),
            missing_albedo=materials.Count(m=>!m.mainTexture),
            missing_normal=materials.Count(m=>!m.HasProperty("_BumpMap")||!m.GetTexture("_BumpMap")),
            bounds_min=new[]{bounds.min.x,bounds.min.y,bounds.min.z}, bounds_max=new[]{bounds.max.x,bounds.max.y,bounds.max.z}, material_names=materials.Select(m=>m.name+" : "+m.shader.name).ToArray() };
    }
    static GameObject Save(GameObject root,string name) {
        var prefab=PrefabUtility.SaveAsPrefabAsset(root,ResourcesDir+name+".prefab",out bool success);
        if(!success || !prefab) throw new IOException("Failed to write "+name);
        return prefab;
    }
    static Mesh Cylinder(float r,float h) {
        const int n=32;
        var vertices=new List<Vector3>();
        for(int y=0;y<2;y++)for(int i=0;i<n;i++) {
            float a=i*2*Mathf.PI/n;
            vertices.Add(new Vector3(Mathf.Cos(a)*r,(y-.5f)*h,Mathf.Sin(a)*r));
        }
        var triangles=new List<int>();
        for(int i=0;i<n;i++) {
            int j=(i+1)%n;
            triangles.AddRange(new[]{i,n+i,j,j,n+i,n+j});
            if(i>0&&i<n-1) triangles.AddRange(new[]{0,i,i+1,n,n+i+1,n+i});
        }
        var mesh=new Mesh();mesh.SetVertices(vertices);mesh.SetTriangles(triangles,0);mesh.RecalculateNormals();
        return mesh;
    }
    static void Assemble(MRConfig config,Scene scene,List<ImportLevel> raw) {
        var materials=config.materials.ToDictionary(m=>MRData.Key(m.name),MakeMaterial);
        var root=new GameObject("Validation");
        SceneManager.MoveGameObjectToScene(root,scene);
        var entries=new LOD[config.levels.Length];
        var pivots=config.parts.groups.ToDictionary(g=>g.name,g=>new GameObject(MRData.Pivot(g)).transform);
        foreach(var pivot in pivots.Values) {
            SceneManager.MoveGameObjectToScene(pivot.gameObject,scene);
            pivot.SetParent(root.transform,false);
        }
        var owners=config.parts.groups.SelectMany(g=>g.nodes.Select(n=>new {key=MRData.Key(n),g.name})).ToDictionary(x=>x.key,x=>x.name);
        Vector3 sign=Vector3.one;
        Vector3 Convert(float[] v)=>Vector3.Scale(MRData.Vec(v),sign);
        Transform Parent(string name)=>string.IsNullOrEmpty(name)?root.transform:pivots[name];
        for(int lod=0;lod<entries.Length;lod++) {
            string path=$"Assets/MeshRecipe/LOD{lod}/model.fbx";
            var asset=AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if(!asset) throw new IOException("FBX not imported: "+path);
            var model=(GameObject)PrefabUtility.InstantiatePrefab(asset,scene);
            var level=Inspect(model,lod);
            if(level.missing_materials!=0 || level.triangles!=config.levels[lod].triangles)
                throw new InvalidOperationException("FBX topology/material mismatch: "+path);
            raw.Add(level);
            if(lod==0) {
                Save(model,"RawLOD0");
                sign=MRData.InferSigns(config,model);
                foreach(var g in config.parts.groups) pivots[g.name].position=Convert(g.center);
                foreach(var g in config.parts.groups) {
                    var parent=Parent(g.parent);
                    if(parent.IsChildOf(pivots[g.name])) throw new InvalidOperationException("Cyclic pivot graph: "+g.name);
                    pivots[g.name].SetParent(parent,true);
                }
            }
            var renderers=model.GetComponentsInChildren<MeshRenderer>(true);
            foreach(var r in renderers) {
                r.sharedMaterials=r.sharedMaterials.Select(m=>materials[MRData.Key(m.name)]).ToArray();
                PrefabUtility.RecordPrefabInstancePropertyModifications(r);
            }
            Save(model,"LOD"+lod);
            PrefabUtility.UnpackPrefabInstance(model,PrefabUnpackMode.Completely,InteractionMode.AutomatedAction);
            var nodes=model.GetComponentsInChildren<MeshRenderer>(true).ToDictionary(r=>MRData.Key(r.name));
            if(!owners.Keys.All(nodes.ContainsKey)) throw new InvalidOperationException("Missing moving part in "+path);
            foreach(var pair in nodes) {
                var r=pair.Value;
                r.transform.SetParent(owners.TryGetValue(pair.Key,out string group)?pivots[group]:root.transform,true);
                r.name=MRData.Piece(lod,pair.Key);
            }
            if(!model.GetComponent<MeshRenderer>()) Object.DestroyImmediate(model);
            entries[lod]=new LOD(config.levels[lod].min_pixels/1080f,nodes.Values.Cast<Renderer>().ToArray());
        }
        for(int i=0;i<config.parts.colliders.Length;i++) {
            var row=config.parts.colliders[i];
            var child=new GameObject("Collider_"+i);
            SceneManager.MoveGameObjectToScene(child,scene);
            child.transform.SetParent(Parent(row.group),false);
            child.transform.position=Convert(row.center);
            if(row.shape=="box") child.AddComponent<BoxCollider>().size=MRData.Vec(row.size);
            else if(row.shape=="cylinder") {
                var cylinder=Cylinder(row.radius,row.height);
                AssetDatabase.CreateAsset(cylinder,Output+"Cylinder_"+i+".asset");
                child.transform.rotation=Quaternion.FromToRotation(Vector3.up,Convert(row.axis));
                var collider=child.AddComponent<MeshCollider>();
                collider.sharedMesh=cylinder; collider.convex=true;
            } else throw new InvalidOperationException("Unsupported collider: "+row.shape);
        }
        var lodGroup=root.AddComponent<LODGroup>();
        lodGroup.SetLODs(entries);lodGroup.localReferencePoint=Convert(config.center);
        lodGroup.size=2*config.radius;lodGroup.fadeMode=LODFadeMode.None;
        Save(root,"Validation");

        // Use a separate set of materials so activating the recommendation
        // never changes the fixed 16-condition comparison.
        root.name="Recommended";
        if(config.recommended_mode=="base") {
            Object.DestroyImmediate(lodGroup);
            foreach(var entry in entries.Skip(1)) foreach(var r in entry.renderers) Object.DestroyImmediate(r.gameObject);
        }
        var placement=materials.ToDictionary(pair=>pair.Value,pair=>{
            var copy=new Material(pair.Value);
            copy.enableInstancing=config.recommended_mode=="combined" && config.recommended_copies>1 && copy.renderQueue<3000;
            AssetDatabase.CreateAsset(copy,Output+"Placement_"+pair.Key+".mat");
            return copy;
        });
        foreach(var r in root.GetComponentsInChildren<MeshRenderer>()) r.sharedMaterials=r.sharedMaterials.Select(m=>placement[m]).ToArray();
        Save(root,"Recommended");
    }
    [MenuItem("MeshRecipe/Generate Prefabs")]
    public static void GeneratePrefabs() {
        var config=MRData.Load();
        Directory.CreateDirectory(config.results_root);
        PrepareFolder(Output); PrepareFolder(ResourcesDir);
        AssetDatabase.Refresh();
        var raw=new List<ImportLevel>();
        var scene=EditorSceneManager.NewPreviewScene();
        try {
            Assemble(config,scene,raw);
            AssetDatabase.SaveAssets();
            File.WriteAllText(Path.Combine(config.results_root,"import.json"),JsonUtility.ToJson(new ImportReport {
                engine=Application.unityVersion,gpu=SystemInfo.graphicsDeviceName,status="automatic_setup",raw_import=raw.ToArray(),
                source_manifest_sha256=config.source_manifest_sha256,prefab=ResourcesDir+"Recommended.prefab",
                recommended_mode=config.recommended_mode,recommended_copies=config.recommended_copies,
                lods=config.recommended_mode=="base"?1:config.levels.Length,pivots=config.parts.groups.Length,colliders=config.parts.colliders.Length,
                adjustments="Generated URP/Lit materials, shared pivot hierarchy, native LODGroup and persistent colliders. Benchmark uses Validation.prefab."
            },true));
        } finally {
            EditorSceneManager.ClosePreviewScene(scene);
            foreach(var dir in new[]{Output,ResourcesDir}) File.WriteAllText(dir+".meshrecipe",FileIndex(dir));
        }
    }
    public static void RebuildPlayer() => Build();
    public static void Build() {
        if(!Application.isBatchMode) throw new InvalidOperationException("Use MeshRecipe/Generate Prefabs in the editor");
        try {
            GeneratePrefabs();
            var scene=EditorSceneManager.NewScene(NewSceneSetup.EmptyScene,NewSceneMode.Single);
            new GameObject("MeshRecipe Test Runner").AddComponent<MeshRecipeRunner>();
            if(!EditorSceneManager.SaveScene(scene,TestScene)) throw new IOException("Unable to save verification scene");
            File.WriteAllText(Output+".meshrecipe",FileIndex(Output));
            var result=BuildPipeline.BuildPlayer(new BuildPlayerOptions { scenes=new[]{TestScene},
                locationPathName="Build/MeshRecipeUnity.exe",target=BuildTarget.StandaloneWindows64,options=BuildOptions.Development });
            if(result.summary.result!=UnityEditor.Build.Reporting.BuildResult.Succeeded) throw new Exception("Player build failed: "+result.summary.result);
            EditorApplication.Exit(0);
        } catch(Exception e) { Debug.LogException(e); EditorApplication.Exit(1); }
    }
}
