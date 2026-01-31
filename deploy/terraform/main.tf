resource "kubernetes_namespace" "ns" {
  metadata {
    name = var.namespace
  }
}

resource "helm_release" "intentguard" {
  name       = var.release_name
  namespace  = kubernetes_namespace.ns.metadata[0].name
  chart      = "../helm/intentguard-ai"

  set {
    name  = "global.imageRepo"
    value = var.image_repo
  }

  set {
    name  = "global.imageTag"
    value = var.image_tag
  }
}
