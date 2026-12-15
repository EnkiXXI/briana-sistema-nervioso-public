// Copy only this Editor file into a backed-up SDK3 avatar project.
using System;
using System.Linq;
using UnityEngine;
using UnityEditor;
using VRC.SDK3.Avatars.Components;
using VRC.SDK3.Avatars.ScriptableObjects;
using VRC.SDK3.Dynamics.Contact.Components;
using VRC.Core;
using Object = UnityEngine.Object;

public static class SNAContactPilot {
    static readonly HumanBodyBones[] Bones = { HumanBodyBones.Head, HumanBodyBones.LeftHand, HumanBodyBones.RightHand };
    const string Prefix = "SNAPilot_";
    [MenuItem("Tools/SNA/Create contact test copy")]
    static void Create() {
        var src = Selection.activeGameObject;
        if (Application.isPlaying || !src || !src.scene.IsValid() || src.transform.parent ||
            UnityEditor.SceneManagement.PrefabStageUtility.GetCurrentPrefabStage() != null)
            throw new InvalidOperationException("Selecciona la raíz del avatar en una escena de prueba fuera de Play Mode.");
        var animator = src.GetComponent<Animator>();
        var desc = src.GetComponent<VRCAvatarDescriptor>();
        if (!animator || !animator.isHuman || !desc || Bones.Any(b => !animator.GetBoneTransform(b)))
            throw new InvalidOperationException("Requiere humanoide SDK3 con cabeza y ambas manos.");
        var original = desc.expressionParameters;
        if (!desc.customExpressions || !original || original.parameters == null)
            throw new InvalidOperationException("Prepara primero una copia con Expression Parameters propios y Custom Expressions activo.");
        if (original.parameters.Any(p => p.name != null && p.name.StartsWith(Prefix)) ||
            src.GetComponentsInChildren<Transform>(true).Any(x => x.name.StartsWith(Prefix)))
            throw new InvalidOperationException("Ya existen sensores de prueba.");
        if (!EditorUtility.DisplayDialog("SNA", "Crear una copia inactiva con tres receptores locales y una copia de los parámetros en Assets. Revisa las posiciones y el presupuesto del SDK.", "Crear", "Cancelar")) return;
        string path = AssetDatabase.GenerateUniqueAssetPath("Assets/SNA_Pilot_Params.asset");
        GameObject copy = null;
        try {
            copy = Object.Instantiate(src);
            copy.name = src.name + "_SNA_TEST";
            copy.SetActive(false);
            foreach (var pipeline in copy.GetComponentsInChildren<PipelineManager>(true))
                pipeline.blueprintId = "";
            var cloned = Object.Instantiate(original);
            cloned.parameters = cloned.parameters.Concat(Bones.Select(b => new VRCExpressionParameters.Parameter {
                name = Prefix + b, valueType = VRCExpressionParameters.ValueType.Bool,
                defaultValue = 0, saved = false, networkSynced = false
            })).ToArray();
            var rig = copy.GetComponent<Animator>();
            foreach (var b in Bones) {
                var go = new GameObject(Prefix + b);
                go.transform.SetParent(rig.GetBoneTransform(b), false);
                var scale = go.transform.lossyScale;
                float maxScale = Mathf.Max(Mathf.Abs(scale.x), Mathf.Abs(scale.y), Mathf.Abs(scale.z));
                if (maxScale < .001f) throw new InvalidOperationException("Escala de hueso inválida.");
                var so = new SerializedObject(go.AddComponent<VRCContactReceiver>());
                void SetEnum(string field,string value) {
                    var p = so.FindProperty(field);
                    int i = Array.IndexOf(p.enumNames,value);
                    if (i < 0) throw new InvalidOperationException("Revisa la versión del SDK y " + field);
                    p.enumValueIndex = i;
                }
                SetEnum("shapeType","Sphere");
                SetEnum("receiverType","Constant");
                so.FindProperty("radius").floatValue = (b == HumanBodyBones.Head ? .105f : .055f) / maxScale;
                so.FindProperty("allowSelf").boolValue = false;
                so.FindProperty("allowOthers").boolValue = true;
                so.FindProperty("localOnly").boolValue = true;
                so.FindProperty("parameter").stringValue = Prefix + b;
                var tags = so.FindProperty("collisionTags");
                tags.arraySize = 2;
                tags.GetArrayElementAtIndex(0).stringValue = "Hand";
                tags.GetArrayElementAtIndex(1).stringValue = "Finger";
                so.ApplyModifiedPropertiesWithoutUndo();
            }
            AssetDatabase.CreateAsset(cloned,path);
            copy.GetComponent<VRCAvatarDescriptor>().expressionParameters = cloned;
            Undo.RegisterCreatedObjectUndo(copy, "SNA test copy");
            Selection.activeGameObject = copy;
            Debug.Log("SNA: revisa copia, parámetros y FX. Asset independiente: " + path);
        } catch {
            if (copy) Object.DestroyImmediate(copy);
            throw;
        }
    }
}
