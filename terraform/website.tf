locals {
  rendered_index = replace(
    replace(
      replace(
        file("${path.module}/../website/index.html"),
        "__APP_VERSION__",
        filemd5("${path.module}/../website/app.js")
      ),
      "__STYLES_VERSION__",
      filemd5("${path.module}/../website/styles.css")
    ),
    "__LOGO_VERSION__",
    filemd5("${path.module}/../website/techderby.png")
  )

  website_files = {
    "index.html" = {
      path          = null
      content       = local.rendered_index
      content_type  = "text/html; charset=utf-8"
      cache_control = "no-cache, max-age=0, must-revalidate"
    }
    "styles.css" = {
      path          = "${path.module}/../website/styles.css"
      content       = null
      content_type  = "text/css; charset=utf-8"
      cache_control = "public, max-age=300"
    }
    "app.js" = {
      path          = "${path.module}/../website/app.js"
      content       = null
      content_type  = "application/javascript; charset=utf-8"
      cache_control = "public, max-age=300"
    }
    "config.js" = {
      path          = "${path.module}/../website/config.js"
      content       = null
      content_type  = "application/javascript; charset=utf-8"
      cache_control = "no-store, max-age=0"
    }
    "favicon.svg" = {
      path          = "${path.module}/../website/favicon.svg"
      content       = null
      content_type  = "image/svg+xml"
      cache_control = "public, max-age=86400"
    }
    "techderby.png" = {
      path          = "${path.module}/../website/techderby.png"
      content       = null
      content_type  = "image/png"
      cache_control = "public, max-age=86400"
    }
  }
}

resource "aws_s3_object" "site" {
  for_each = local.website_files

  bucket        = aws_s3_bucket.website.id
  key           = each.key
  source        = each.value.path
  content       = each.value.content
  source_hash   = each.value.path != null ? filemd5(each.value.path) : md5(each.value.content)
  content_type  = each.value.content_type
  cache_control = each.value.cache_control

  depends_on = [
    aws_s3_bucket_server_side_encryption_configuration.website,
    aws_s3_bucket_versioning.website,
  ]
}
