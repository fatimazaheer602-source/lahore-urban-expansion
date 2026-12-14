<?xml version="1.0" encoding="UTF-8"?>
<!-- Prediction uncertainty, 0 (certain) to 100 (all classes equally likely). -->
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>entropy</Name>
    <UserStyle>
      <Title>Uncertainty</Title>
      <FeatureTypeStyle>
        <Rule>
          <RasterSymbolizer>
            <ColorMap type="ramp">
              <ColorMapEntry color="#ffffff" quantity="0" opacity="0" label="0 certain"/>
              <ColorMapEntry color="#dadaeb" quantity="20"/>
              <ColorMapEntry color="#9e9ac8" quantity="50" label="50"/>
              <ColorMapEntry color="#54278f" quantity="100" label="100 uncertain"/>
            </ColorMap>
          </RasterSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>
